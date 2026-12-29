"""Поиск по текстам рекомендаций и решения врача по гипотезам."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..facts.repository import lock_patient
from ..hypotheses.repository import Conflict, board, guidelines, same_decision, save
from ..models import Patient

router = APIRouter(prefix="/api", tags=["Гипотезы и клинические рекомендации"])
Database = Annotated[Session, Depends(get_session)]
Note = Annotated[str, Field(max_length=4000, pattern=r"^[^\x00]*$")]
Reference = Annotated[str, Field(pattern=r"^KR[0-9]{1,12}:K[0-9]{1,10}:[0-9a-f]{12}$")]


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=250, pattern=r"^[^\x00]+$")
    description: Note = ""
    status: Literal["proposed", "accepted", "rejected", "needs_data"] = "proposed"
    origin: Literal["clinician", "model"] = "clinician"
    pro: list[UUID] = Field(default_factory=list, max_length=100)
    contra: list[UUID] = Field(default_factory=list, max_length=100)
    guideline_ids: list[Reference] = Field(default_factory=list, max_length=100)
    missing: Note = ""
    next_step: Note = ""
    rationale: Note = ""

    @model_validator(mode="after")
    def check_references(self):
        facts = self.pro + self.contra
        if len(set(facts)) != len(facts):
            raise ValueError("Один факт нельзя указать несколько раз")
        if len(set(self.guideline_ids)) != len(self.guideline_ids):
            raise ValueError("Пункт КР уже добавлен")
        if self.status != "proposed" and not self.rationale:
            raise ValueError("Обоснуйте решение")
        if self.status == "accepted" and not (self.pro and self.guideline_ids):
            raise ValueError("Для принятия гипотезы нужны довод за и пункт КР")
        return self


class Revision(Decision):
    version: int = Field(strict=True, gt=0)


def _patient(db, code):
    patient = db.scalar(select(Patient).where(Patient.code == code))
    if not patient:
        raise HTTPException(404, "Пациент не найден")
    return patient


@router.get("/guidelines")
def list_guidelines(db: Database, q: str = Query("", max_length=250), include_archived: bool = False):
    return guidelines(db, q, include_archived)


@router.get("/patients/{code}/hypotheses")
def list_hypotheses(code: str, db: Database):
    return board(db, _patient(db, code))


def _save(db, code, body, hypothesis_id=None):
    decision = body.model_dump(mode="json")
    if "origin" not in body.model_fields_set:
        decision.pop("origin")
    try:
        return save(db, _patient(db, code), decision, hypothesis_id)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/patients/{code}/hypotheses")
def create_hypothesis(code: str, body: Decision, db: Database, request_id: UUID | None = None):
    if request_id:
        db.info["hypothesis_request"] = request_id
    return _save(db, code, body)


class SharedDecision(Revision):
    id: UUID


class Handover(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["clinical.hypotheses.v1"]
    patient_id: UUID
    hypotheses: list[SharedDecision] = Field(min_length=1, max_length=500)


@router.post("/patients/{code}/hypotheses/export")
def export_hypotheses(code: str, db: Database):
    """Выгрузить только действующие версии без цитат, исходных документов и данных учётных записей."""
    patient = _patient(db, code)
    rows = board(db, patient)
    items = [{k: row[k] for k in SharedDecision.model_fields} for row in rows if not row["needs_review"]]
    if not items or len(items) > 500:
        raise HTTPException(422, "Для переноса требуется от 1 до 500 гипотез с актуальными основаниями")
    return Handover(format="clinical.hypotheses.v1", patient_id=patient.id, hypotheses=items)


@router.post("/patients/{code}/hypotheses/import")
def import_hypotheses(code: str, body: Handover, db: Database):
    """Передать предложения на вычитку. Сама загрузка файла не меняет ни одного решения."""
    patient = _patient(db, code)
    if body.patient_id != patient.id:
        raise HTTPException(409, "Файл относится к другой карте")
    lock_patient(db, patient.id)
    records = {row["id"]: row for row in board(db, patient)}
    if len({h.id for h in body.hypotheses}) != len(body.hypotheses):
        raise HTTPException(422, "В файле повторяются гипотезы")
    changes = []
    for imported in body.hypotheses:
        row = records.get(str(imported.id))
        if not row or row["needs_review"] or row["version"] != imported.version:
            raise HTTPException(409, "Состав карты изменился. Сверьте гипотезы и выгрузите актуальную версию")
        if row["origin"] != imported.origin:
            raise HTTPException(422, "Нельзя менять источник гипотезы")
        item = imported.model_dump(mode="json")
        if any(set(item[k]) - set(row[k]) for k in ("pro", "contra", "guideline_ids")):
            raise HTTPException(422, "Новые основания добавьте через редактор после проверки источников")
        if not same_decision(item, {k: row[k] for k in item}):
            changes.append(item)
    return {"drafts": changes, "unchanged": len(body.hypotheses) - len(changes)}


@router.put("/patients/{code}/hypotheses/{hypothesis_id}")
def update_hypothesis(code: str, hypothesis_id: UUID, body: Revision, db: Database):
    return _save(db, code, body, hypothesis_id)
