"""Карточка пациента с предложенными фактами, курсами и противоречиями."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..model_gateway import route_for
from ..models import Document, IngestionRun, Patient
from .courses import summarize
from .repetitions import compare_records
from .repository import as_dict, load_facts, text_documents


def overview(session: Session, patient: Patient, *, verified_only: bool = False) -> dict:
    # Если задание завершится во время чтения, интерфейс всё равно запросит свежую карту.
    queued = session.scalar(
        select(IngestionRun.id)
        .where(
            IngestionRun.patient_id == patient.id,
            IngestionRun.kind == "extraction",
            IngestionRun.status == "queued",
        )
        .limit(1)
    )
    states = list(session.scalars(text_documents(patient.id).with_only_columns(Document.extraction_status)))
    items = [as_dict(f) for f in load_facts(session, patient.id)]
    comparisons = compare_records(session, patient.id, items)
    if verified_only:
        # Повторный расчёт исключает влияние непроверенных назначений на границы курсов.
        items = [f for f in items if f["status"] in {"confirmed", "corrected"} and not f.get("review_reason")]
    items.sort(key=lambda i: (i.get("date") or "9999", i["sources"][0]["doc_id"], i["start"], i["label"]))
    latest = session.scalar(
        select(IngestionRun)
        .where(
            IngestionRun.patient_id == patient.id,
            IngestionRun.kind == "extraction",
            IngestionRun.status != "queued",
        )
        .order_by(IngestionRun.finished_at.desc())
        .limit(1)
    )
    return {
        "facts": items,
        "comparisons": comparisons if not verified_only else [],
        **summarize(items, gap_days=settings.course_gap_days),
        "pending": states.count("pending"),
        "failed": states.count("failed") + states.count("model_failed"),
        "model_failed": states.count("model_failed"),
        "documents": len(states),
        "model_available": bool(route_for(patient.data_class)),
        "queued": queued is not None,
        "last_run": {"status": latest.status, "report": latest.report} if latest else None,
    }
