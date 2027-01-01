"""Карточка пациента с предложенными фактами, курсами и противоречиями."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..assistant.grouping import group_facts
from ..assistant.hints import pending_count
from ..config import settings
from ..extraction.catalog import active_catalog
from ..extraction.windows import windows
from ..model_gateway import route_for
from ..models import Document, IngestionRun, Patient
from .courses import course_views, summarize
from .model_fields import model_limits
from .repetitions import compare_records
from .repository import as_dict, load_facts, text_documents


def overview(session: Session, patient: Patient, *, verified_only: bool = False) -> dict:
    # Если задание завершится во время чтения, интерфейс всё равно запросит свежую карту.
    queued = session.scalar(
        select(IngestionRun)
        .where(
            IngestionRun.patient_id == patient.id,
            IngestionRun.kind == "extraction",
            IngestionRun.status == "queued",
        )
        .order_by(IngestionRun.started_at)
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
    facts = load_facts(session, patient.id)
    items = [as_dict(f) for f in facts]
    if not verified_only and any(f.confirmation_status in {"confirmed", "corrected"} for f in facts):
        with active_catalog(session):
            limits = model_limits(facts)
        for item in items:
            if reason := limits.get(item["id"]):
                item["model_limit_reason"] = reason
    comparisons = compare_records(session, patient.id, items)
    if verified_only:
        # Повторный расчёт исключает влияние непроверенных назначений на границы курсов.
        items = [f for f in items if f["status"] in {"confirmed", "corrected"} and not f.get("review_reason")]
    items.sort(
        key=lambda i: (
            i.get("date") or "9999",
            i["sources"][0]["doc_id"] if i["sources"] else "",
            i["start"],
            i["label"],
        )
    )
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
    summary = summarize(items, gap_days=settings.course_gap_days)
    groups = group_facts(items, summary["conflicts"])
    # Разные значения за один период нужно сверить и перед групповым принятием.
    # Одинаковые ссылки на дозы и отрицания уже есть в сводке курсов.
    summary["conflicts"].extend(
        issue for group in groups for issue in group["conflicts"] if issue["kind"] in {"amount", "frequency"}
    )
    waiting = set(queued.report.get("remaining_ids", [])) if queued and queued.report.get("auto_continue") else set()
    deferred = sum(item["failed"] and item["id"] in waiting for item in plan)
    for item in plan:
        if item["id"] in waiting:
            item["failed"] = False
    return {
        "facts": items,
        "comparisons": comparisons if not verified_only else [],
        **summary,
        **({"medication_courses": course_views(items, gap_days=settings.course_gap_days)} if not verified_only else {}),
        "related_groups": groups if not verified_only else [],
        "pending": states.count("pending"),
        "failed": states.count("failed") + states.count("model_failed") - deferred,
        "model_failed": states.count("model_failed") - deferred,
        "assistant_pending": pending_count(session, patient) if not verified_only else 0,
        "documents": len(states),
        "model_available": bool(route),
        "model_review": bool(route and settings.model_review),
        "model_route": ("local" if route.local else "synthetic") if route else None,
        "comparing_documents": bool(queued and queued.report.get("link_scope")),
        "model_progress": {
            "processed": sum(
                call.get("status") == "ok" and not call.get("meaning_review")
                for call in queued.report.get("model_calls", [])
            ),
            "total": queued.report["total_parts"] + sum(
                bool(call.get("subdivided")) for call in queued.report.get("model_calls", [])
            ),
        } if queued and queued.report.get("total_parts") else None,
        "model_plan": plan,
        "queued": queued is not None,
        "last_run": {"status": latest.status, "report": latest.report} if latest else None,
    }
