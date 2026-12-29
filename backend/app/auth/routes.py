"""Вход, управление учётными записями и чтение журналов."""

import secrets
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, StrictBool
from sqlalchemy import delete, func, select, text, tuple_
from sqlalchemy.exc import IntegrityError

from ..config import settings
from ..models import Account, AuditEvent, LoginSession
from .access import COOKIE, IDLE, Database, token_hash
from .accounts import Role, matches, normalize, password_hash

router = APIRouter(prefix="/api", tags=["Доступ"])


class User(BaseModel):
    id: UUID
    login: str
    role: Role
    active: bool
    created_at: datetime


class CurrentUser(User):
    idle_seconds_left: float


def current_user(account: Account, seconds: float) -> CurrentUser:
    fields = User.model_validate(account, from_attributes=True).model_dump()
    return CurrentUser(**fields, idle_seconds_left=seconds)


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login: str
    password: SecretStr


class NewAccount(Credentials):
    role: Role


class UpdateAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role | None = None
    active: StrictBool | None = None
    password: SecretStr | None = None


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr
    new_password: SecretStr


@router.post("/auth/login")
def login(
    body: Credentials, db: Database, request: Request, response: Response
) -> CurrentUser:
    account = db.scalar(
        select(Account).where(Account.login == normalize(body.login)).with_for_update()
    )
    db.info["object_id"] = account.id if account else None
    password = body.password.get_secret_value()
    if (
        len(password) > 256
        or not matches(account, password)
        or not account
        or not account.active
    ):
        raise HTTPException(401, "Неверный логин или пароль")
    db.info["actor"] = account.login
    previous = token_hash(request.cookies.get(COOKIE, ""))
    db.execute(
        delete(LoginSession).where(
            (LoginSession.last_activity <= func.now() - IDLE)
            | (LoginSession.token_hash == previous)
        )
    )
    token = secrets.token_urlsafe(32)
    db.add(LoginSession(account_id=account.id, token_hash=token_hash(token)))
    response.set_cookie(
        COOKIE,
        token,
        httponly=True,
        samesite="strict",
        path="/api",
        secure=settings.auth_cookie_secure or request.url.scheme == "https",
    )
    return current_user(account, IDLE.total_seconds())


@router.get("/auth/me")
def me(db: Database) -> CurrentUser:
    return current_user(db.info["account"], db.info["idle_seconds_left"])


@router.post("/auth/activity", status_code=204)
def activity():
    """Время обновляет общая проверка сеанса."""


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Database):
    db.execute(
        delete(LoginSession).where(
            LoginSession.token_hash == token_hash(request.cookies[COOKIE])
        )
    )
    response.delete_cookie(COOKIE, path="/api")


@router.post("/auth/password", status_code=204)
def change_password(body: PasswordChange, response: Response, db: Database):
    account = db.get(
        Account, db.info["account"].id, with_for_update=True, populate_existing=True
    )
    old = body.current_password.get_secret_value()
    new = body.new_password.get_secret_value()
    if len(old) > 256 or not matches(account, old):
        raise HTTPException(422, "Текущий пароль неверен")
    if old == new:
        raise HTTPException(422, "Новый пароль должен отличаться от текущего")
    account.password_hash = password_hash(new)
    db.execute(delete(LoginSession).where(LoginSession.account_id == account.id))
    response.delete_cookie(COOKIE, path="/api")


@router.get("/admin/users")
def users(db: Database) -> list[User]:
    return list(db.scalars(select(Account).order_by(Account.login)))


@router.post("/admin/users", status_code=201)
def create(body: NewAccount, db: Database) -> User:
    account = Account(
        login=normalize(body.login),
        role=body.role,
        password_hash=password_hash(body.password.get_secret_value()),
    )
    db.add(account)
    try:
        db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Логин уже занят") from exc
    db.info["object_id"] = account.id
    return account


@router.patch("/admin/users/{user_id}")
def edit(user_id: UUID, body: UpdateAccount, db: Database) -> User:
    db.info["object_id"] = user_id
    if not body.model_fields_set or any(
        getattr(body, k) is None for k in body.model_fields_set
    ):
        raise HTTPException(422, "Укажите изменяемые поля")
    account = db.get(Account, user_id, populate_existing=True)
    if not account:
        raise HTTPException(404, "Пользователь не найден")
    if body.role is not None:
        account.role = body.role
    if body.active is not None:
        account.active = body.active
    if body.password is not None:
        account.password_hash = password_hash(body.password.get_secret_value())
    modified = db.is_modified(account)
    if not db.scalar(
        select(Account.id).where(Account.role == "admin", Account.active).limit(1)
    ):
        raise HTTPException(409, "Нужен хотя бы один активный администратор")
    if modified:
        db.execute(delete(LoginSession).where(LoginSession.account_id == account.id))
    return account


@router.get("/admin/audit")
def audit(
    db: Database, limit: int = Query(100, ge=1, le=500), cursor: UUID | None = None
):
    query = select(AuditEvent)
    if cursor:
        event = db.get(AuditEvent, cursor)
        if not event:
            raise HTTPException(404, "Запись журнала не найдена")
        query = query.where(
            tuple_(AuditEvent.created_at, AuditEvent.id) < (event.created_at, event.id)
        )
    return list(
        db.scalars(
            query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(
                limit
            )
        )
    )


@router.get("/admin/gateway")
def gateway(
    db: Database, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)
):
    # Выбираем только метрики, не выдаём отчёт целиком или связь с пациентом.
    rows = db.execute(
        text("""
        WITH calls AS (
            SELECT agent AS actor, id, item
            FROM ingestion_run CROSS JOIN LATERAL jsonb_array_elements(report->'model_calls') AS item
            WHERE kind IN ('extraction', 'suggestion', 'comparison_assist', 'context_assist', 'fragment_assist', 'fact_assist')
            UNION ALL
            SELECT actor, id, metrics AS item FROM guideline_call
        )
        SELECT actor, item->>'at' AS at, item->>'route' AS route, item->>'class' AS class,
               item->>'cost_usd' AS cost_usd, item->>'model' AS model, item->>'status' AS status,
               item->'elapsed_ms' AS elapsed_ms
        FROM calls
        ORDER BY item->>'at' DESC, id LIMIT :limit OFFSET :offset
    """),
        {"limit": limit, "offset": offset},
    )
    return rows.mappings().all()
