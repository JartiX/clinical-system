"""Сохраняем задания вместе с загрузкой, обрабатываем после её фиксации в БД."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..facts.repository import lock_patient, text_documents
from ..model_gateway import route_for, route_revision
from ..models import Document, IngestionRun, Patient
from .pipeline import extract_patient

logger = logging.getLogger(__name__)


def enqueue(
    session: Session, patient: Patient, *, use_model=False, retry_only=False, agent="local", selected=None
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
        if existing.report.get("use_model") == use_model and (
            not use_model
            or (
                existing.report.get("document_ids") == document_ids
                and existing.report.get("retry_only") == retry_only
                and existing.report.get("route_revision") == revision
            )
        ):
            return existing
    run = IngestionRun(
        patient_id=patient.id,
        kind="extraction",
        status="queued",
        agent=agent,
        report={
            "use_model": use_model,
            "retry_only": retry_only,
            "attempt": 0,
            "document_ids": document_ids,
            **({"route_revision": revision} if use_model else {}),
        },
    )
    session.add(run)
    session.flush()
    return run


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
                run.report = {"reason": "route_changed", "attempt": attempt}
                session.flush()
                return True
            report = extract_patient(
                session,
                patient,
                use_model=options.get("use_model", False),
                retry_only=options.get("retry_only", False),
                run=run,
                model_documents=set(options.get("document_ids", [])),
            )
            run.report = {**report, "attempt": attempt}
            retry_ids = sorted(
                doc["id"] for doc in report["failed_documents"] if doc["reason"] == "unavailable"
            )
            retry = bool(retry_ids)
    except Exception as exc:  # noqa: BLE001 — неисправное задание не должно останавливать очередь
        logger.error("Ошибка обработки задания %s (%s)", run.id, type(exc).__name__)
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.report = {"attempt": attempt, "reason": "extraction_error"}
        retry = isinstance(exc, SQLAlchemyError)
    if retry and attempt < 3:
        session.add(
            IngestionRun(
                patient_id=run.patient_id,
                kind="extraction",
                status="queued",
                agent=run.agent,
                started_at=datetime.now(UTC) + timedelta(seconds=5 * attempt),
                report={
                    **options,
                    "attempt": attempt,
                    **({"retry_only": True, "document_ids": retry_ids} if run.status == "partial" else {}),
                },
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
