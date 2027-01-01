"""Общий контроль доступа и атомарная запись действий вместе с изменениями."""

import hashlib
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import (
    Account,
    AuditEvent,
    Document,
    Fact,
    IngestionRun,
    LoginSession,
    Patient,
    SourceFile,
)

Database = Annotated[Session, Depends(get_session)]
COOKIE = "clinical_session"
IDLE = timedelta(minutes=30)
RESOURCES = {
    "doc_id": Document,
    "fact_id": Fact,
    "run_id": IngestionRun,
    "file_id": SourceFile,
}


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clinical_report(report: dict) -> dict:
    private = {"model_calls", "route_revision", "comparison_origin", "remaining_ids", "batch_totals", "auto_continue"}
    private.update({"context_batches", "context_documents", "chain_result", "chain_cache", "cache_documents",
                    "link_scope", "extraction_report"})
    return {k: v for k, v in report.items() if k not in private}


def clinical_session_active(db: Session, patient: Patient) -> bool:
    """Долгий запрос не должен вернуть данные после отзыва сеанса или смены прав."""
    role = db.scalar(
        select(Account.role)
        .join(LoginSession)
        .where(
            LoginSession.token_hash == db.info["session_digest"],
            LoginSession.last_activity > func.clock_timestamp() - IDLE,
            Account.id == db.info["account_id"],
            Account.active,
        )
    )
    return role == "doctor" or (role == "expert" and patient.data_class == "synthetic")


def _clinical_access(request: Request, db: Session, account: Account) -> None:
    if account.role not in {"doctor", "expert"}:
        raise HTTPException(403, "Доступ к картам запрещён")
    params = request.path_params
    if "code" in params:
        code = params["code"]
        if "\x00" in code:
            raise HTTPException(422, "Недопустимый код пациента")
        creating = request.method == "POST" and request.scope["route"].path.endswith(
            ("/files", "/files/check")
        )
        if creating:
            # При одновременном создании карты проверка класса должна видеть первую загрузку.
            db.execute(select(func.pg_advisory_xact_lock(func.hashtext(code))))
        patient = db.scalar(select(Patient).where(Patient.code == code))
        if patient is None:
            if creating:
                return
            raise HTTPException(404, "Пациент не найден")
        db.info["object_id"] = patient.id
        if account.role == "expert" and patient.data_class != "synthetic":
            raise HTTPException(404, "Пациент не найден")
    for key, model in RESOURCES.items():
        if key not in params:
            continue
        try:
            oid = UUID(params[key])
        except ValueError as exc:
            raise HTTPException(404, "Объект не найден") from exc
        db.info["object_id"] = oid
        if account.role == "expert":
            query = (
                select(Patient.id)
                .join(model, model.patient_id == Patient.id)
                .where(model.id == oid, Patient.data_class == "synthetic")
            )
            if model is not IngestionRun:
                query = query.where(model.data_class == "synthetic")
            if db.scalar(query) is None:
                raise HTTPException(404, "Объект не найден")


def _authorize(request: Request, db: Session, path: str) -> None:
    # Клиент работает через однодоменный прокси. Произвольный заголовок требует
    # предварительного запроса CORS, который сервер для чужих источников не разрешает.
    write = request.method not in {"GET", "HEAD"}
    if write and (
        request.headers.get("X-Requested-With") != "XMLHttpRequest"
        or request.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}
    ):
        raise HTTPException(403, "Запрос отклонён. Обновите страницу.")
    if path == "/api/auth/login":
        return
    if write and path.startswith("/api/admin/"):
        # После ожидания конкурентной смены прав заново проверяем полномочия.
        db.execute(text("LOCK TABLE account IN SHARE ROW EXCLUSIVE MODE"))
    digest = token_hash(request.cookies.get(COOKIE, ""))
    valid = (
        LoginSession.token_hash == digest,
        LoginSession.last_activity > func.now() - IDLE,
    )
    row = db.execute(
        select(Account, LoginSession.last_activity, func.now())
        .join(LoginSession)
        .where(*valid, Account.active)
    ).one_or_none()
    if not row:
        raise HTTPException(401, "Войдите в систему")
    account, last_activity, now = row
    db.info["idle_seconds_left"] = (last_activity + IDLE - now).total_seconds()
    db.info.update(
        account=account,
        account_id=account.id,
        session_digest=digest,
        actor=account.login,
        object_id=account.id,
    )
    if request.headers.get("X-User-Id", str(account.id)) != str(account.id):
        raise HTTPException(401, "Пользователь изменился. Обновите страницу.")
    if path.startswith("/api/admin/"):
        if account.role != "admin":
            raise HTTPException(403, "Нужны права администратора")
    elif not path.startswith("/api/auth/"):
        db.info["object_id"] = None
        _clinical_access(request, db, account)
    if write and path not in {"/api/auth/logout", "/api/auth/password"}:
        # Чтение при фоновом опросе не считается активностью.
        touched = db.execute(update(LoginSession).where(*valid).values(last_activity=func.now()))
        if not touched.rowcount:
            raise HTTPException(401, "Сеанс завершён")


def access(request: Request, db: Database):
    """Фиксировать ответ только после проверки, выполнения операции и записи в журнал."""
    path = request.scope["route"].path
    if path == "/api/health":
        yield
        return
    db.info.update(actor=None, object_id=None)

    def record(status: int):
        if path != "/api/auth/me" and (path != "/api/auth/activity" or status >= 400):
            db.add(
                AuditEvent(
                    actor=db.info["actor"],
                    object_id=db.info["object_id"],
                    action=f"{request.method} {path}",
                    status=status,
                )
            )
        db.commit()

    try:
        _authorize(request, db, path)
        yield
        record(request.scope["route"].status_code or 200)
    except Exception as exc:
        db.rollback()
        status = (
            exc.status_code
            if isinstance(exc, HTTPException)
            else 422
            if isinstance(exc, RequestValidationError)
            else 500
        )
        record(status)
        raise
