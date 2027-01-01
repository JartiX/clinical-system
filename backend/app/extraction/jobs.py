"""Сохраняем задания вместе с загрузкой, обрабатываем после её фиксации в БД."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..assistant.document_links import compare_documents
from ..config import settings
from ..db import SessionLocal
from ..facts.repository import lock_patient, text_documents
from ..model_gateway import route_for, route_revision
from ..models import Document, IngestionRun, Patient
from .pipeline import extract_patient
from .windows import windows

logger = logging.getLogger(__name__)


def enqueue(
    session: Session, patient: Patient, *, use_model=False, retry_only=False, agent="local", selected=None,
    compare_fragments=False,
):
    lock_patient(session, patient.id)
    revision = route_revision(route_for(patient.data_class)) if use_model else None
    if use_model and revision is None:
        raise ValueError("Для этого класса данных не настроен разрешённый шлюз")
    query = text_documents(patient.id).with_only_columns(Document.id)
    if retry_only:
        query = query.where(Document.extraction_status == "model_failed")
    document_ids = sorted(str(i) for i in session.scalars(query)) if use_model else []
    if selected is not None:
        if (
            not use_model
            or not selected
            or len(set(selected)) != len(selected)
            or not set(selected).issubset(document_ids)
        ):
            raise ValueError("Выбранные документы изменились. Обновите карту.")
        document_ids = sorted(set(selected))
    if retry_only and not document_ids:
        raise ValueError("Нет документов для повторной обработки")
    if use_model and not document_ids:
        raise ValueError("В карте нет текстовых документов")
    # Повторный клик и параллельные вкладки не должны создавать ещё один платный запуск.
    for existing in session.scalars(
        select(IngestionRun).where(
            IngestionRun.patient_id == patient.id,
            IngestionRun.kind == "extraction",
            IngestionRun.status == "queued",
        )
    ):
        if use_model and existing.report.get("use_model"):
            if existing.report.get("route_revision") != revision:
                raise ValueError("Маршрут модели изменился. Дождитесь остановки текущего разбора.")
            if document_ids == existing.report.get("document_ids") or (
                retry_only and set(document_ids).issubset(existing.report.get("remaining_ids", []))
            ):
                return existing
            raise ValueError("Дождитесь окончания обработки выбранных документов.")
        if not use_model and not existing.report.get("use_model"):
            return existing
    total_parts = 0
    if use_model:
        parts_query = query.with_only_columns(Document.text, Document.model_cursor).where(
            Document.id.in_(document_ids)
        )
        for content, offset in session.execute(parts_query.execution_options(yield_per=10)):
            cursor = (offset or 0) if retry_only else 0
            total_parts += sum(1 for _ in windows(content, cursor))
    run = IngestionRun(
        patient_id=patient.id,
        kind="extraction",
        status="queued",
        agent=agent,
        report={
            "use_model": use_model,
            "compare_fragments": bool(use_model and compare_fragments),
            "retry_only": retry_only,
            "attempt": 0,
            "document_ids": document_ids,
            **(
                {"route_revision": revision, "total_parts": total_parts, "auto_continue": True}
                if use_model
                else {}
            ),
        },
    )
    session.add(run)
    session.flush()
    return run


def _record_batch(run, options, report):
    """Сохраняем одну задачу и исходный выбор до обработки последней части."""
    failures = report["failed_documents"]
    remaining = [doc["id"] for doc in failures if doc["reason"] == "limit"]
    if not remaining and not options.get("remaining_ids"):
        return False
    previous = options.get("batch_totals", {})
    totals = {
        key: previous.get(key, 0) + report.get(key, 0)
        for key in ("created", "updated", "retired", "rejected", "model_added", "model_refined", "hints")
    }
    calls = options.get("model_calls", []) + report["model_calls"]
    errors = {item["id"]: item for item in options.get("failed_documents", [])}
    errors.update({item["id"]: item for item in failures if item["reason"] != "limit"})
    if remaining and report["model_calls"] and options.get("auto_continue"):
        run.status = "queued"
        run.finished_at = None
        run.report = {
            **options,
            "remaining_ids": remaining,
            "batch_totals": totals,
            "model_calls": calls,
            "failed_documents": list(errors.values()),
        }
        return True
    # При отсутствии прогресса автоматический повтор мог бы зациклиться.
    errors.update({item["id"]: item for item in failures if item["reason"] == "limit"})
    report.update(totals, model_calls=calls, model_parts=len(calls), failed_documents=list(errors.values()))
    report["masked_parts"] = sum(bool(call.get("masked")) for call in calls)
    report["review_incomplete"] = sum(bool(call.get("review_incomplete")) for call in calls)
    report["model_failed"] = sum(d["reason"] != "invalid_document" for d in errors.values())
    run.status = "partial" if errors else "done"
    return False


def _compare_batch(session, patient, run, options, report, scope):
    try:
        with session.begin_nested():
            saved = compare_documents(session, patient, scope, run.agent, options["route_revision"], queued=True)
    except Exception as error:  # noqa: BLE001 — сбой сопоставления не отменяет извлечение
        logger.warning("Сверка фрагментов не завершена (%s)", type(error).__name__)
        run.report = {**report, "context_failed": True}
        return
    if saved is None:
        run.status = "queued"
        run.finished_at = None
        run.report = {**options, "link_scope": sorted(scope), "extraction_report": report}


def run_next(session: Session) -> bool:
    # Незавершённая транзакция откатится при остановке процесса. Задание останется в очереди.
    now = datetime.now(UTC)
    run = session.scalar(
        select(IngestionRun)
        .where(
            IngestionRun.kind == "extraction",
            IngestionRun.status == "queued",
            IngestionRun.started_at <= now,
        )
        .order_by(IngestionRun.started_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not run:
        return False
    options = run.report
    attempt = options.get("attempt", 0) + 1
    try:
        with session.begin_nested():
            patient = session.get(Patient, run.patient_id)
            if options.get("use_model") and (
                not options.get("route_revision")
                or route_revision(route_for(patient.data_class)) != options["route_revision"]
            ):
                run.status = "failed"
                run.finished_at = datetime.now(UTC)
                run.report = {
                    "reason": "route_changed",
                    "attempt": attempt,
                    "model_calls": options.get("model_calls", []),
                }
                session.flush()
                return True
            if options.get("link_scope"):
                report = options["extraction_report"]
                lock_patient(session, patient.id)
                run.report = report
                run.status = "partial" if report["failed_documents"] else "done"
                run.finished_at = datetime.now(UTC)
                _compare_batch(session, patient, run, options, report, set(options["link_scope"]))
                session.flush()
                return True
            report = extract_patient(
                session,
                patient,
                use_model=options.get("use_model", False),
                retry_only=bool(options.get("remaining_ids")) or options.get("retry_only", False),
                run=run,
                model_documents=set(options.get("remaining_ids", options.get("document_ids", []))),
            )
            if options.get("use_model") and _record_batch(run, options, report):
                session.flush()
                return True
            run.report = {**report, "attempt": attempt}
            retry_ids = sorted(
                doc["id"] for doc in report["failed_documents"] if doc["reason"] == "unavailable"
            )
            retry = bool(retry_ids)
            if options.get("use_model") and options.get("compare_fragments") and not (retry and attempt < 3):
                omitted = {entry["id"] for entry in report["failed_documents"]}
                scope = set(options.get("context_documents", options["document_ids"])) - omitted
                if scope:
                    _compare_batch(session, patient, run, options, run.report, scope)
    except Exception as exc:  # noqa: BLE001 — неисправное задание не должно останавливать очередь
        logger.error("Ошибка обработки задания %s (%s)", run.id, type(exc).__name__)
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.report = {
            "attempt": attempt,
            "reason": "extraction_error",
            "model_calls": options.get("model_calls", []),
        }
        retry = isinstance(exc, SQLAlchemyError)
    if retry and attempt < 3:
        retry_options = dict(options)
        if run.status == "partial":
            # Временные сбои повторяем отдельно, без переноса уже учтённых вызовов.
            retry_options = {
                "use_model": True,
                "retry_only": True,
                "document_ids": retry_ids,
                "route_revision": options["route_revision"],
                "auto_continue": options.get("auto_continue", False),
                "compare_fragments": options.get("compare_fragments", False),
                "context_documents": sorted(
                    set(options.get("context_documents", options.get("document_ids", [])))
                    - {doc["id"] for doc in report["failed_documents"] if doc["reason"] != "unavailable"}
                ),
            }
        else:
            # Метрики предыдущих партий остаются только у одного задания.
            run.report = {"attempt": attempt, "reason": "extraction_error"}
        session.add(
            IngestionRun(
                patient_id=run.patient_id,
                kind="extraction",
                status="queued",
                agent=run.agent,
                started_at=datetime.now(UTC) + timedelta(seconds=5 * attempt),
                report={**retry_options, "attempt": attempt},
            )
        )
    session.flush()
    return True


def _work_once():
    with SessionLocal.begin() as session:
        return run_next(session)


async def _worker():
    while True:
        try:
            if await asyncio.to_thread(_work_once):
                continue
        except SQLAlchemyError as exc:
            logger.error("Очередь временно недоступна (%s)", type(exc).__name__)
        await asyncio.sleep(1)


@asynccontextmanager
async def worker_lifespan(_app):
    if not settings.extraction_worker:
        yield
        return
    from ..hypotheses.checks import work

    workers = [asyncio.create_task(_worker()), asyncio.create_task(work())]
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
