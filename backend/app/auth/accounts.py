"""Проверка учётных данных и создание первого администратора."""

import re
import secrets
from threading import BoundedSemaphore
from typing import Literal

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models import Account, AuditEvent

Role = Literal["doctor", "expert", "admin"]
_hasher = PasswordHasher(type=Type.ID)
# Ограничиваем пиковую память при параллельной проверке паролей.
_slots = BoundedSemaphore(3)
_dummy = _hasher.hash(secrets.token_urlsafe())


def normalize(login: str) -> str:
    login = login.strip().lower()
    if not re.fullmatch(r"[\w.-]{1,64}", login):
        raise HTTPException(
            422, "Логин должен содержать от 1 до 64 букв, цифр или знаков . _ -"
        )
    return login


def password_hash(password: str) -> str:
    if not 12 <= len(password) <= 256 or not password.strip():
        raise HTTPException(422, "Пароль должен содержать от 12 до 256 символов")
    with _slots:
        return _hasher.hash(password)


def matches(account: Account | None, password: str) -> bool:
    with _slots:
        try:
            return _hasher.verify(
                account.password_hash if account else _dummy, password
            )
        except VerificationError:
            return False


def bootstrap(db: Session, login: str, password: str) -> None:
    db.execute(text("LOCK TABLE account IN SHARE ROW EXCLUSIVE MODE"))
    if db.scalar(select(Account.id).limit(1)):
        raise HTTPException(
            409, "Учётные записи уже существуют. Обратитесь к администратору."
        )
    account = Account(
        login=normalize(login), password_hash=password_hash(password), role="admin"
    )
    db.add(account)
    db.flush()
    db.add(
        AuditEvent(
            actor=account.login, object_id=account.id, action="bootstrap", status=201
        )
    )
