"""Автоматическая сверка выбранных документов. Храним позиции, а не копии текста."""

import hashlib
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..facts.repository import load_facts, text_documents
from ..model_gateway import Gateway, GatewayError, route_for, route_revision
from ..model_privacy import require_safe_text, screened_synthetic_text, sources_match
from ..models import Document, Fragment, IngestionRun
from .context_pairs import _links, prompt
from .fragment_selection import batches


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
            if (not 0 <= start < end <= len(text) or part.text != body or "■" in body or len(body) > 14000):
                skipped = True
                continue
            rows[part.id] = {
                "fragment_id": str(part.id), "doc_id": str(doc.id), "ordinal": part.ordinal,
                "text": body, "start": start, "type": doc.doc_type, "date": doc.doc_date, "topics": set(), "intents": set(),
            }
    for fact in load_facts(db, patient.id):
        if fact.confirmation_status == "rejected":
            continue
        for source in fact.sources:
            if row := rows.get(source.fragment_id):
                row["topics"].add(fact.fact_type + ":" + (fact.code or fact.value["label"].casefold()))
                if intent := fact.value.get("intent"):
                    row["intents"].add(intent)
    return list(rows.values()), skipped


def _reports(db, patient, limit=None):
    return db.scalars(select(IngestionRun).where(
        IngestionRun.patient_id == patient.id, IngestionRun.kind == "context_assist",
        IngestionRun.report.has_key("context_batches"),
    ).order_by(IngestionRun.started_at.desc(), IngestionRun.id.desc()).limit(limit))


def _positions(pair):
    return {"kind": pair["kind"], **{
        side: {field: pair[side][field] for field in ("fragment_id", "start", "end")}
        for side in ("first", "second")
    }}


def compare_documents(db, patient, scope, actor, revision):
    """Вызывается под блокировкой карты после последней партии извлечения."""
    route = route_for(patient.data_class)
    if not route or revision != route_revision(route):
        raise GatewayError("blocked")
    rows, skipped = _rows(db, patient, scope)
    cache = {}
    for previous in _reports(db, patient, limit=30):
        for entry in previous.report["context_batches"]:
            cache.setdefault(entry["key"], entry)
    gateway = Gateway(route, patient.data_class)
    saved = []
    failed = 0
    started = datetime.now(UTC)
    for group in batches(rows):
        snapshot = {f"S{i}": row for i, row in enumerate(group, 1)}
        try:
            request = prompt(snapshot, patient)
            ids = ",".join(row["fragment_id"] for row in group)
            key = hashlib.sha256((revision + ids + request).encode()).hexdigest()
            if key in cache:
                saved.append(cache[key])
                continue
            result = _links(gateway.complete(request, links=True), snapshot)
            saved.append({"key": key, "pairs": [_positions(pair) for pair in result["links"]],
                              "discarded": result["discarded"]})
        except (GatewayError, ValueError, KeyError, TypeError):
            failed += 1
    count = sum(len(entry["pairs"]) for entry in saved)
    discarded = sum(entry["discarded"] for entry in saved)
    status = "ready" if count else "empty"
    if failed or skipped or discarded:
        status = "failed" if failed and not saved else "partial"
    db.add(IngestionRun(
        patient_id=patient.id, kind="context_assist", agent=actor, started_at=started,
        finished_at=datetime.now(UTC), status="done" if status in {"ready", "empty"} else status,
        report={"context_batches": saved, "document_ids": sorted(scope), "count": count,
                    "context_status": status, "discarded": discarded, "model_calls": gateway.calls,
                    "skipped_fragments": skipped, "failed_batches": failed},
    ))


def _restore(position, fragments):
    part, doc = fragments[position["fragment_id"]]
    start, end = position["start"], position["end"]
    if not part.start_offset <= start < end <= part.end_offset:
        raise ValueError()
    return dict(**position, doc_id=str(doc.id), title=doc.title, date=doc.doc_date,
                quote=doc.text[start:end], before=doc.text[max(start-120, part.start_offset):start],
                after=doc.text[end:min(end+120, part.end_offset)])


def current_links(db, patient):
    """Не выдаём цитаты из отозванных, заменённых или чужих источников."""
    last = _reports(db, patient, limit=1).first()
    if not last:
        return {"links": [], "status": "none", "documents": 0, "discarded": 0}
    report = last.report
    scope = {UUID(key) for key in report["document_ids"]}
    empty = {"links": [], "status": "stale", "documents": len(scope), "discarded": 0}
    if not sources_match(db, patient, scope):
        return empty
    pairs = [p for batch in report["context_batches"] for p in batch["pairs"]]
    ids = {UUID(p[side]["fragment_id"]) for p in pairs for side in ("first", "second")}
    records = db.execute(select(Fragment, Document).join(Document, Fragment.document_id == Document.id)
                         .where(Fragment.id.in_(ids), Document.id.in_(scope)))
    fragments = {str(f.id): (f, doc) for f, doc in records if f.text == doc.text[f.start_offset:f.end_offset]}
    try:
        links = [{"kind": p["kind"], "first": _restore(p["first"], fragments),
                      "second": _restore(p["second"], fragments)} for p in pairs]
    except (ValueError, KeyError):
        return empty
    return {
        "links": links, "status": report["context_status"], "documents": len(scope),
        "discarded": report["discarded"], "failed_batches": report.get("failed_batches", 0),
        "skipped_fragments": report.get("skipped_fragments", last.status == "partial" and not report["discarded"]),
    }
