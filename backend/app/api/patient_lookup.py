"""Получение карты по коду для обработчиков, прошедших общий контроль доступа."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Patient


def require_patient(db: Session, code: str, *, lock: bool = False, include_code: bool = False) -> Patient:
    query = select(Patient).where(Patient.code == code)
    if lock:
        query = query.with_for_update()
    patient = db.scalar(query)
    if patient is None:
        raise HTTPException(404, f"пациент {code} не найден" if include_code else "Пациент не найден")
    return patient
