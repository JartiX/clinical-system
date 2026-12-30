"""Чтение и проверка рассчитанных результатов опросников без изменения ответов и суммы."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..auth.access import Database
from ..ingest.questionnaires import confirmation_issue
from ..models import Fact, FactSource, Fragment, IngestionRun
from .patient_lookup import require_patient

router = APIRouter(prefix="/api")


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["confirmed", "rejected"]
    version: int = Field(strict=True, gt=0)
    note: str | None = Field(default=None, max_length=2000)


@router.post("/patients/{code}/measurements/{fact_id}/review", tags=["Опросники"])
def review(code: str, fact_id: uuid.UUID, body: Decision, db: Database):
    # Та же блокировка карты, что при загрузке новой версии документа и отзыве файла.
    patient = require_patient(db, code, lock=True)
    fact = db.scalar(
        select(Fact)
        .where(
            Fact.id == fact_id,
            Fact.patient_id == patient.id,
            Fact.fact_type == "measurement",
            Fact.value.has_key("instrument"),
        )
        .with_for_update()
    )
    if not fact:
        raise HTTPException(404, "Измерение не найдено")
    if (
        not fact.is_current
        or fact.version != body.version
        or not fact.sources
        or any(
            not s.fragment.document.is_current
            or s.fragment.document.patient_id != patient.id
            or s.fragment.document.source_file.status != "active"
            for s in fact.sources
        )
    ):
        raise HTTPException(409, "Измерение или источник изменились. Обновите карту и повторите проверку.")
    if body.status == fact.confirmation_status:
        raise HTTPException(409, "Это решение уже принято")
    if not body.note and (body.status == "rejected" or fact.confirmation_status != "unconfirmed"):
        raise HTTPException(422, "Укажите причину отклонения или пересмотра решения")
    if body.status == "confirmed" and (issue := confirmation_issue(fact.value, db)):
        raise HTTPException(422, issue)

    # После возврата отозванного файла текущая версия может быть старше последней сохранённой.
    latest = db.scalar(
        select(func.max(Fact.version)).where(
            Fact.patient_id == patient.id,
            Fact.logical_key == fact.logical_key,
        )
    )
    run = IngestionRun(
        patient_id=patient.id,
        kind="measurement_review",
        agent=db.info["actor"],
        status="done",
        finished_at=datetime.now(UTC),
        report={"status": body.status, "version": latest + 1},
    )
    db.add(run)
    db.flush()
    fact.is_current = False
    new = Fact(
        patient_id=patient.id,
        ingestion_run_id=run.id,
        logical_key=fact.logical_key,
        version=latest + 1,
        supersedes_id=fact.id,
        fact_type=fact.fact_type,
        code=fact.code,
        value={**fact.value, "reviewer": run.agent, "review_note": body.note or None},
        negated=fact.negated,
        occurred_start=fact.occurred_start,
        occurred_end=fact.occurred_end,
        occurred_precision=fact.occurred_precision,
        known_at=fact.known_at,
        epistemic_status=fact.epistemic_status,
        confirmation_status=body.status,
        data_class=fact.data_class,
        created_by=run.agent,
        sources=[
            FactSource(fragment_id=s.fragment_id, quote_start=s.quote_start, quote_end=s.quote_end, quote=s.quote)
            for s in fact.sources
        ],
    )
    db.add(new)
    db.flush()
    return {"id": str(new.id), "version": new.version, "status": body.status}


@router.get("/patients/{code}/measurements")
def patient_measurements(code: str, session: Database) -> list[dict]:
    from ..instruments import scoring_key

    def eligible(fact, issue):
        instrument, _ = scoring_key(fact.value, session)
        return bool(
            instrument and instrument.loinc_total and instrument.loinc_total == fact.code
            and fact.confirmation_status == "confirmed" and not issue
        )

    patient = require_patient(session, code, include_code=True)
    facts = session.scalars(
        select(Fact)
        .where(
            Fact.patient_id == patient.id,
            Fact.is_current.is_(True),
            Fact.fact_type == "measurement",
            Fact.value.has_key("instrument"),
        )
        .options(selectinload(Fact.sources))
        .order_by(Fact.occurred_start)
    ).all()
    fragment_docs = dict(
        session.execute(
            select(Fragment.id, Fragment.document_id).where(
                Fragment.id.in_([s.fragment_id for f in facts for s in f.sources])
            )
        ).all()
    )
    result = []
    for f in facts:
        issue = confirmation_issue(f.value, session)
        result.append({
            "id": str(f.id),
            "version": f.version,
            "can_confirm": issue is None,
            "confirmation_issue": issue,
            "model_eligible": eligible(f, issue),
            "instrument_version": f.value.get("instrument_version", 1),
            "code": f.code,
            "date": f.occurred_start.isoformat() if f.occurred_start else None,
            "epistemic_status": f.epistemic_status,
            "confirmation_status": f.confirmation_status,
            "value": f.value,
            "sources": [
                {
                    "fragment_id": str(s.fragment_id),
                    "document_id": str(fragment_docs.get(s.fragment_id)),
                    "quote_start": s.quote_start,
                    "quote_end": s.quote_end,
                }
                for s in f.sources
            ],
        })
    return result
