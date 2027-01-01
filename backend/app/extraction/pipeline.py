"""Извлечение на актуальных версиях документов и согласование изменений с проверкой врача."""

import uuid
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import settings
from ..facts.reconciliation import reconcile
from ..facts.repository import text_documents
from ..facts.versions import latest_facts, lock_patient, restored_facts
from ..model_gateway import Gateway, GatewayError, route_for
from ..model_privacy import sources_match
from ..models import Document, Fact, IngestionRun, Patient
from .catalog import active_catalog, catalog_revision, relevant_revision
from .collection import add_calculations, collect
from .model import InterruptedExtraction, model_candidates
from .occurrences import bind_occurrences, bind_repeats
from .proposals import merge_checked
from .retention import bind_rule_revisions, keep_reviewed_proposals, preserve_context
from .rules import extract
from .term_discovery import TermDiscovery


def _completed_revision(doc, previous):
    """Смена несвязанных понятий не отменяет уже оплаченные части документа."""
    fragments = {part.id for part in doc.fragments}
    codes = {
        (fact.fact_type, fact.code)
        for fact in previous.values()
        if fact.is_current and fact.code and fact.value.get("source_method") == "model"
        and any(s.fragment_id in fragments and s.quote_start < doc.model_cursor for s in fact.sources)
    }
    return relevant_revision(doc.text[:doc.model_cursor], codes)


def extract_patient(session: Session, patient: Patient, **options) -> dict:
    with active_catalog(session):
        return _extract_patient(session, patient, **options)


def _extract_patient(
    session: Session,
    patient: Patient,
    *,
    use_model=False,
    agent="web",
    retry_only=False,
    run=None,
    restored_sources=frozenset(),
    restored_fact_ids=None,
    model_documents=None,
) -> dict:
    patient = lock_patient(session, patient.id)
    route = route_for(patient.data_class)
    if use_model and not route:
        raise ValueError("Для этого класса данных не настроен разрешённый шлюз")
    gateway = Gateway(route, patient.data_class) if use_model else None
    revision = catalog_revision() if use_model else None
    docs = list(session.scalars(text_documents(patient.id).options(selectinload(Document.fragments))))
    if retry_only and run is None and not any(doc.extraction_status == "model_failed" for doc in docs):
        raise ValueError("Нет документов для повторной обработки")
    if run is None:
        run = IngestionRun(
            id=uuid.uuid4(), patient_id=patient.id, kind="extraction", agent=agent, status="running"
        )
        session.add(run)
        session.flush()
    report = {
        "documents": len(docs),
        "created": 0,
        "updated": 0,
        "retired": 0,
        "unchanged": 0,
        "rejected": 0,
        "model_failed": 0,
        "model_calls": [],
        "failed_documents": [],
    }
    values, evidence_map, keep_model, keep_failed = {}, defaultdict(dict), set(), set()
    previous = latest_facts(session, patient)
    # Уточнение остаётся в цепочке версий и после автоматического обновления.
    # Текущий запуск мог лишь добавить замечание к уже проверенной формулировке.
    reviewed_keys = session.scalars(
        select(Fact.logical_key).join(IngestionRun, Fact.ingestion_run_id == IngestionRun.id).where(
            Fact.patient_id == patient.id, IngestionRun.kind == "extraction_review",
        ).distinct()
    )
    reviewed = {
        prior.id for key in reviewed_keys if (prior := previous.get(key))
        and prior.is_current and prior.confirmation_status == "unconfirmed"
    }
    paused = []
    restored = restored_facts(session, patient, previous, restored_sources, restored_fact_ids)
    for doc in docs:
        try:
            candidates = [c for c in extract(doc.text, doc.doc_date, doc.doc_type) if not c.get("derived")]
        except (ValueError, ArithmeticError, IndexError, KeyError):
            doc.extraction_status = "failed"
            report["failed_documents"].append({"id": str(doc.id), "reason": "invalid_document"})
            keep_failed.update(fr.id for fr in doc.fragments)
            continue
        bind_occurrences(doc, candidates, previous)
        local_count = len(candidates)
        retry = doc.extraction_status == "model_failed"
        # У запроса есть фиксированный состав. Новые и изменённые документы в него не входят.
        requested = gateway and (model_documents is None or str(doc.id) in model_documents)
        complete = False
        if not retry or requested:
            doc.extraction_status = "done"
        if requested and (not retry_only or retry):
            discovery = TermDiscovery(doc)
            if not retry_only:
                doc.model_cursor = 0
                doc.model_catalog = None
            elif doc.model_cursor:
                # Предыдущие части уже сохранены и не участвуют в повторном вызове.
                keep_model.update(fr.id for fr in doc.fragments)
            call_start = len(gateway.calls)
            try:
                if not sources_match(session, patient, [doc.id]):
                    raise GatewayError("blocked")
                if doc.model_cursor and doc.model_catalog not in (revision, _completed_revision(doc, previous)):
                    # Не тратим бюджет на повтор с начала без явного выбора врача.
                    raise GatewayError("catalog_changed")
                from_model, rejected = model_candidates(doc, gateway, candidates, discovery=discovery)
            except GatewayError as exc:
                if isinstance(exc, InterruptedExtraction):
                    doc.model_cursor = exc.cursor
                    doc.model_catalog = None
                    if exc.cursor:
                        paused.append(doc)
                    report["rejected"] += exc.discarded
                    merge_checked(session, doc, previous, candidates, exc.items, report, discovery)
                doc.extraction_status = "model_failed"
                report["model_failed"] += 1
                report["failed_documents"].append(
                    {
                        "id": str(doc.id),
                        "reason": str(exc),
                        "processed": doc.model_cursor,
                        "total": len(doc.text),
                    }
                )
            else:
                # Для решения об отсутствии прежнего предложения нужен весь
                # документ, включая все запрошенные проверки смысла.
                calls = [
                    call for call in gateway.calls[call_start:]
                    if not call.get("subdivided") and not call.get("review_retry")
                ]
                complete = (
                    not doc.model_cursor
                    and not any(call.get("review_incomplete") or call.get("masked") for call in calls)
                    and (not settings.model_review or sum(bool(c.get("meaning_review")) for c in calls) * 2 == len(calls))
                )
                if not complete:
                    keep_model.update(fr.id for fr in doc.fragments)
                doc.model_cursor = 0
                doc.model_catalog = None
                report["rejected"] += rejected
                merge_checked(session, doc, previous, candidates, from_model, report, discovery, complete=complete)
            report["model_parts"] = len(gateway.calls)
        else:
            keep_model.update(fr.id for fr in doc.fragments)
        if doc.extraction_status == "model_failed":
            keep_model.update(fr.id for fr in doc.fragments)
        if requested:
            report["model_added"] = report.get("model_added", 0) + len(candidates) - local_count
            report["model_refined"] = report.get("model_refined", 0) + sum(
                bool(item.get("model_subject") or item.get("model_suggestion"))
                for item in candidates[:local_count]
            )
        bind_repeats(doc, candidates, previous)
        preserve_context(doc, candidates, previous, reviewed, complete=complete)
        add_calculations(doc, candidates, previous, restored, restored_sources)
        collect(doc, candidates, values, evidence_map, report)
    if gateway:
        report["model_calls"] = gateway.calls
        report["review_incomplete"] = sum(bool(call.get("review_incomplete")) for call in gateway.calls)
        report["masked_parts"] = sum(bool(call.get("masked")) for call in gateway.calls)
    refreshed = {fr.id for doc in docs for fr in doc.fragments} - keep_failed - keep_model
    keep_reviewed_proposals(session, patient, values, evidence_map, previous, reviewed, refreshed=refreshed)
    bind_rule_revisions(values, evidence_map, previous)
    reconcile(
        session,
        patient,
        run,
        docs,
        previous,
        values,
        evidence_map,
        keep_model,
        report,
        restored_sources,
        keep_failed=keep_failed,
        restored=restored,
    )
    if paused:
        session.flush()
        current = latest_facts(session, patient)
        for doc in paused:
            doc.model_catalog = _completed_revision(doc, current)
    run.report = report
    run.status = "partial" if report["failed_documents"] else "done"
    run.finished_at = datetime.now(UTC)
    session.flush()
    return report


def refresh(
    session: Session, patient_id: uuid.UUID, *, restored_sources=frozenset(), restored_fact_ids=None
) -> None:
    """Обычная правка или загрузка никогда не инициирует платный вызов."""
    patient = session.get(Patient, patient_id)
    if session.scalar(text_documents(patient_id).with_only_columns(Document.id).limit(1)) or session.scalar(
        select(Fact.id)
        .where(
            Fact.patient_id == patient_id,
            Fact.logical_key.startswith("extracted:"),
            Fact.is_current.is_(True),
        )
        .limit(1)
    ):
        extract_patient(
            session,
            patient,
            agent="local",
            restored_sources=restored_sources,
            restored_fact_ids=restored_fact_ids,
        )
