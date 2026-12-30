"""HTTP-интерфейс проверки фактов."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.access import clinical_report
from ..db import get_session
from ..extraction.jobs import enqueue
from ..extraction.pipeline import refresh
from ..facts import batch
from ..facts.overview import overview
from ..facts.repository import StaleFact, as_dict, is_text_fact, load_facts, review_fact
from ..facts.schema import CodeMismatch, Review
from ..models import Fact, Patient

router = APIRouter(prefix="/api", tags=["Факты"])
Database = Annotated[Session, Depends(get_session)]


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use_model: bool = False
    retry_only: bool = False
    document_ids: list[uuid.UUID] | None = Field(default=None, min_length=1)


def _patient(db, code):
    patient = db.scalar(select(Patient).where(Patient.code == code))
    if not patient:
        raise HTTPException(404, "Пациент не найден")
    return patient


@router.get("/patients/{code}/facts")
def facts(code: str, db: Database, verified_only: bool = False):
    result = overview(db, _patient(db, code), verified_only=verified_only)
    eligible = batch.eligible(result)
    for item in result["facts"]:
        item["batch_eligible"] = item["id"] in eligible
    if result["last_run"]:
        result["last_run"]["report"] = clinical_report(result["last_run"]["report"])
    return result


@router.post("/patients/{code}/facts/accept")
def accept_facts(code: str, body: batch.Selection, db: Database):
    try:
        return {"accepted": batch.accept(db, _patient(db, code), body)}
    except StaleFact as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Проверьте состав группы") from exc


@router.post("/patients/{code}/facts/export")
def export_decisions(code: str, body: batch.Export, db: Database):
    try:
        return batch.export_decisions(db, _patient(db, code), body)
    except StaleFact as exc:
        raise HTTPException(409, str(exc)) from exc
    except CodeMismatch as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Нет решений для переноса или черновик содержит ошибки") from exc


@router.post("/patients/{code}/facts/import")
def import_decisions(code: str, body: dict, db: Database):
    try:
        return batch.import_decisions(db, _patient(db, code), batch.Transfer.model_validate(body))
    except StaleFact as exc:
        raise HTTPException(409, str(exc)) from exc
    except CodeMismatch as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Проверьте формат файла и исправленные поля решений") from exc


@router.post("/patients/{code}/extract")
def extract_facts(code: str, body: Extraction, db: Database):
    if body.retry_only and not body.use_model:
        raise HTTPException(422, "Для повтора неудачных запросов включите модель")
    try:
        run = enqueue(
            db,
            _patient(db, code),
            use_model=body.use_model,
            retry_only=body.retry_only,
            selected=[str(i) for i in body.document_ids] if body.document_ids else None,
            agent=db.info["actor"],
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"job_id": str(run.id), "queued": True}


class Decision(Review):
    # Принимаем прежний формат клиента, но автором всегда будет владелец сеанса.
    reviewer: str = Field(default="—", min_length=1, max_length=128)


@router.post("/facts/{fact_id}/review")
def review(fact_id: uuid.UUID, body: Decision, db: Database):
    try:
        result = review_fact(
            db, fact_id, body.model_copy(update={"reviewer": db.info["actor"]})
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except StaleFact as exc:
        raise HTTPException(409, str(exc)) from exc
    except CodeMismatch as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            422, "Проверьте исправленные поля, дату и тип факта"
        ) from exc
    if result.fact_type == "measurement" or body.changes.get("fact_type"):
        refresh(db, result.patient_id)
    return {"id": str(result.id), "version": result.version}


@router.get("/facts/{fact_id}/versions")
def versions(fact_id: uuid.UUID, db: Database):
    fact = db.get(Fact, fact_id)
    if not fact or not is_text_fact(fact):
        raise HTTPException(404, "Факт не найден")
    return [as_dict(f) for f in load_facts(db, fact.patient_id, key=fact.logical_key)]
