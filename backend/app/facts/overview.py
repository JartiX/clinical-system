"""Карточка пациента с предложенными фактами, курсами и противоречиями."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..assistant.hints import pending_count
from ..config import settings
from ..extraction.windows import windows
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
    route = route_for(patient.data_class)
    plan = []
    query = text_documents(patient.id)
    if route and not verified_only:
        states = []
        # Не загружаем все тексты одновременно, особенно при фоновом опросе длинных карт.
        for row in session.execute(
            query.with_only_columns(
                Document.id,
                Document.extraction_status,
                Document.model_cursor,
                Document.title,
                Document.doc_date,
                Document.text,
            ).execution_options(yield_per=10)
        ):
            states.append(row.extraction_status)
            plan.append(
                {
                    "id": str(row.id),
                    "title": row.title,
                    "date": row.doc_date,
                    "parts": sum(1 for _ in windows(row.text)),
                    "processed": row.model_cursor,
                    "total": len(row.text),
                    "failed": row.extraction_status == "model_failed",
                }
            )
    else:
        states = list(session.scalars(query.with_only_columns(Document.extraction_status)))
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
        "assistant_pending": pending_count(session, patient) if not verified_only else 0,
        "documents": len(states),
        "model_available": bool(route),
        "model_route": ("local" if route.local else "synthetic") if route else None,
        "model_limit": settings.model_max_calls,
        "model_plan": plan,
        "queued": queued is not None,
        "last_run": {"status": latest.status, "report": latest.report} if latest else None,
    }
