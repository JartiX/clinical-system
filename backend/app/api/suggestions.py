"""Запрос проверяемых предложений без автоматической записи гипотез."""

import json
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..extraction.catalog import active_catalog
from ..facts.repetitions import compare_records
from ..facts.repository import as_dict, load_facts, lock_patient
from ..hypotheses.repository import Conflict
from ..hypotheses.suggestions import PROMPT, prepare, selected, validate
from ..model_gateway import Gateway, GatewayError, route_for
from ..model_privacy import PRIVACY_MESSAGE, require_safe_text, sources_match
from ..models import IngestionRun, Patient
from .hypotheses import Reference
from .model_session import ClinicalCall

router = APIRouter(prefix="/api", tags=["Гипотезы и клинические рекомендации"])
Database = Annotated[Session, Depends(get_session)]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact_ids: list[UUID] = Field(min_length=1, max_length=20)
    guideline_ids: list[Reference] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def unique(self):
        if any(len(set(ids)) != len(ids) for ids in (self.fact_ids, self.guideline_ids)):
            raise ValueError("Уберите повторяющиеся ссылки")
        return self


def _source_ids(facts):
    return {key: {s.id for s in f.sources} for key, f in facts.items()}


def _check_prompt(prompt, patient):
    # Проверяем именно отправляемые поля, включая названия из изменяемого
    # справочника и комментарии КР. Служебные ссылки F1/G1 не являются текстом.
    packet = json.loads(prompt.removeprefix(PROMPT))
    for group in packet.values():
        for row in group.values():
            for value in row.values():
                if value is None or isinstance(value, bool):
                    continue
                if not isinstance(value, (str, int, float)):
                    raise GatewayError("privacy")
                require_safe_text(str(value), patient_code=patient.code, aliases=patient.aliases)


def _check_evidence(db, patient, facts, ids):
    """Запретить двойной учёт непроверенного совпадения только в предложениях модели."""
    if not sources_match(db, patient, (s.fragment.document_id for f in facts.values() for s in f.sources)):
        raise Conflict("Выберите актуальные источники этой карты")
    if len(ids) < 2:
        return
    items = [as_dict(f) for f in load_facts(db, patient.id)]
    for group in compare_records(db, patient.id, items):
        matching = {r["fact_id"] for r in group["entries"]}.intersection(ids)
        if len(matching) > 1 and group.get("decision") != "separate":
            raise Conflict(
                "У выбранных фактов совпадают записи. Оставьте одно основание или сверьте их в разделе «Повторы»."
            )


@router.post("/patients/{code}/hypotheses/suggest")
def suggest(code: str, body: Selection, db: Database):
    patient = db.scalar(select(Patient).where(Patient.code == code))
    if not patient:
        raise HTTPException(404, "Пациент не найден")
    fact_ids = [str(fid) for fid in body.fact_ids]
    try:
        facts, items = selected(db, patient, fact_ids, body.guideline_ids)
        _check_evidence(db, patient, facts, fact_ids)
        with active_catalog(db):
            prompt, records = prepare(facts, items)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    patient_id = patient.id
    source_ids = _source_ids(facts)
    started = datetime.now(UTC)
    gateway = Gateway(route_for(patient.data_class), patient.data_class)
    result = {"suggestions": [], "discarded": 0}
    try:
        _check_prompt(prompt, patient)
        call = ClinicalCall.begin(db, patient)
        response = gateway.complete(prompt, suggestions=True)
        # Не держим блокировку карты во время сетевого вызова. Перед выдачей
        # сверяем версии и набор источников, включая удаление одной из цитат.
        db.expire_all()
        current = lock_patient(db, patient_id)
        if not call.valid(db, current, gateway):
            raise Conflict()
        facts, items = selected(db, current, fact_ids, body.guideline_ids)
        _check_evidence(db, current, facts, fact_ids)
        if _source_ids(facts) != source_ids:
            raise Conflict()
        with active_catalog(db):
            current_prompt, _ = prepare(facts, items)
        if current_prompt != prompt:
            raise Conflict()
        result["suggestions"], result["discarded"] = validate(response, records, facts, items)
    except (Conflict, ValueError):
        result["error"] = "За время запроса изменились основания. Обновите карту и выберите их заново."
    except GatewayError as exc:
        result["error"] = {
            "privacy": PRIVACY_MESSAGE,
            "blocked": "Для этой карты нет доступного маршрута модели.",
            "invalid_response": "Ответ модели не прошёл проверку формата.",
            "refused": "Шлюз отклонил запрос.",
        }.get(str(exc), "Шлюз модели временно недоступен.")
    db.add(
        IngestionRun(
            patient_id=patient_id,
            kind="suggestion",
            agent=db.info["actor"],
            started_at=started,
            finished_at=datetime.now(UTC),
            status="failed" if "error" in result else "done",
            report={
                "model_calls": gateway.calls,
                "count": len(result["suggestions"]),
                "discarded": result["discarded"],
            },
        )
    )
    return result
