"""Подготовка разрешённых фрагментов и сохранение проверенных цепочек."""

import hashlib
import json
from concurrent.futures import Future
from datetime import UTC, datetime
from threading import Lock
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..config import settings
from ..facts.repository import load_facts, text_documents
from ..model_gateway import Gateway, GatewayError, route_for, route_revision
from ..model_privacy import require_safe_text, screened_synthetic_text, sources_match
from ..models import Document, Fragment, IngestionRun
from .chain_protocol import _FACT_FIELDS
from .chain_quality import check_explanations


def _rows(db, patient, scope):
    documents = list(db.scalars(text_documents(patient.id).where(
        Document.id.in_([UUID(key) for key in scope])
    ).options(selectinload(Document.fragments))))
    if len(documents) != len(scope) or not sources_match(db, patient, [d.id for d in documents]):
        raise GatewayError("blocked")
    rows = {}
    skipped = False
    for doc in documents:
        try:
            if patient.data_class == "synthetic":
                text, _ = screened_synthetic_text(doc.text, patient.code, patient.aliases)
            else:
                require_safe_text(doc.text, patient_code=patient.code, aliases=patient.aliases)
                text = doc.text
        except GatewayError:
            skipped = True
            continue
        for part in doc.fragments:
            start, end = part.start_offset, part.end_offset
            body = text[start:end]
            if not body.strip():
                continue
            if (not 0 <= start < end <= len(text) or part.text != body or "■" in body):
                skipped = True
                continue
            rows[part.id] = {
                "fragment_id": str(part.id), "doc_id": str(doc.id), "ordinal": part.ordinal,
                "text": body, "start": start, "type": doc.doc_type, "date": doc.doc_date, "facts": [],
            }
    for fact in load_facts(db, patient.id):
        if fact.confirmation_status == "rejected":
            continue
        for source in fact.sources:
            row = rows.get(source.fragment_id)
            if not row:
                continue
            fields = {k: v for k, v in fact.value.items() if v is not None and k in _FACT_FIELDS}
            try:
                require_safe_text(*(v for v in fields.values() if isinstance(v, str)),
                                  patient_code=patient.code, aliases=patient.aliases)
            except GatewayError:
                continue
            fields["status"] = fact.confirmation_status
            if fields not in row["facts"]:
                row["facts"].append(fields)
    for row in rows.values():
        row["facts"].sort(key=lambda value: json.dumps(value, sort_keys=True))
    return list(rows.values()), skipped


def _history(db, patient_id):
    return db.scalars(select(IngestionRun).where(
        IngestionRun.patient_id == patient_id, IngestionRun.kind == "context_assist",
        IngestionRun.report.has_key("chain_cache") | IngestionRun.report.has_key("chain_result"),
    ).order_by(IngestionRun.started_at))


def forget_documents(db, patient_id, doc_ids):
    """Удалить производные тексты и ответы, в контекст которых входил удаляемый файл."""
    deleted = set(map(str, doc_ids))
    fragments = set(map(str, db.scalars(select(Fragment.id).where(Fragment.document_id.in_(doc_ids)))))
    for run in _history(db, patient_id):
        result = run.report.get("chain_result")
        scope = result["document_ids"] if result else run.report.get("cache_documents", [])
        if not deleted.intersection(scope):
            continue
        clean = {k: v for k, v in run.report.items() if k not in {"chain_cache", "cache_documents"}}
        if result:
            kept = [
                {**link, "explanation": ""} for link in result["links"]
                if all(src["fragment_id"] not in fragments for src in link["sources"])
            ]
            clean["chain_result"] = {
                **result, "links": kept, "coverage": None, "status": "partial" if kept else "stale",
                "document_ids": sorted(set(scope) - deleted),
            }
        run.report = clean


class BatchFull(Exception):
    """Продолжить поиск в следующей транзакции фоновой очереди."""


class ChainRequests:
    """Сеанс обращений. В потоках нет доступа к сессии БД и изменяемым объектам карты."""

    def __init__(self, route, patient, revision, previous, limit=None):
        self.remaining = limit
        self.route = route
        self.data_class = patient.data_class
        self.code = patient.code
        self.aliases = tuple(patient.aliases or ())
        self.revision = revision
        self.previous = previous
        self.saved = {}
        self.calls = []
        self.lock = Lock()
        self.pending = {}

    def screen(self, value):
        require_safe_text(value, patient_code=self.code, aliases=self.aliases)

    def __call__(self, prompt):
        key = hashlib.sha256((self.revision + prompt).encode()).hexdigest()
        with self.lock:
            if key in self.previous:
                return self.previous[key]
            owner = key not in self.pending
            if owner:
                if self.remaining is not None:
                    if not self.remaining:
                        raise BatchFull()
                    self.remaining -= 1
                self.pending[key] = Future()
            future = self.pending[key]
        if not owner:
            return future.result()
        gateway = Gateway(self.route, self.data_class)
        try:
            response = gateway.complete(prompt, links=True)
        except Exception as error:
            future.set_exception(error)
            raise
        finally:
            with self.lock:
                self.calls.extend(gateway.calls)
        with self.lock:
            self.saved[key] = response
        future.set_result(response)
        return response


def compare_documents(db, patient, scope, actor, revision, *, queued=False):
    """После последней партии извлечения сверить материалы в пределах подтверждённого выбора."""
    from .chain_analysis import analyze
    from .chain_review import annotate

    route = route_for(patient.data_class)
    if not route or revision != route_revision(route):
        raise GatewayError("blocked")
    rows, skipped = _rows(db, patient, scope)
    previous = {}
    for run in _history(db, patient.id):
        previous.update(run.report.get("chain_cache", {}))
    requests = ChainRequests(route, patient, revision, previous, settings.model_max_calls if queued else None)
    started = datetime.now(UTC)
    try:
        result = analyze(rows, requests, workers=3)
        safe = []
        for link in result["links"]:
            try:
                require_safe_text(link["explanation"], patient_code=patient.code, aliases=patient.aliases)
            except GatewayError:
                result["discarded"] += 1
                continue
            safe.append(link)
        links, failures = check_explanations(requests, rows, safe)
        result["failed_batches"] += failures
    except BatchFull:
        if not requests.saved:
            raise GatewayError("unavailable") from None
        db.add(IngestionRun(
            patient_id=patient.id, kind="context_assist", agent=actor, started_at=started,
            finished_at=datetime.now(UTC), status="partial",
            report={"chain_cache": requests.saved, "cache_documents": sorted(scope),
                    "model_calls": requests.calls, "checkpoint": True},
        ))
        return None
    discarded = result["discarded"]
    annotate(db, patient, links)
    discarded += sum("evidence" not in link for link in links)
    links = [link for link in links if "evidence" in link]
    failed = result["failed_batches"]
    done = len(result["processed"])
    status = "ready" if links else "empty"
    if failed or skipped or discarded or done < len(rows):
        status = "failed" if failed and not links else "partial"
    payload = {
        "document_ids": sorted(scope), "links": links, "status": status, "discarded": discarded,
        "coverage": {"eligible": len(rows), "processed": done},
        "skipped_fragments": skipped, "failed_batches": failed,
    }
    run = IngestionRun(
        patient_id=patient.id, kind="context_assist", agent=actor, started_at=started,
        finished_at=datetime.now(UTC), status="done" if status in {"ready", "empty"} else status,
        report={"chain_result": payload, "chain_cache": requests.saved, "count": len(links),
                "discarded": discarded, "model_calls": requests.calls},
    )
    db.add(run)
    return run
