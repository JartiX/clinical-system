"""Дополнительная сверка выбранных фрагментов в пределах одной актуальной карты."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..assistant.chain_review import current_links, decide
from ..assistant.context_pairs import _links, prompt
from ..assistant.plans import Changed
from ..auth.access import Database
from ..facts.repository import lock_patient, text_documents
from ..model_gateway import Gateway, GatewayError, route_for
from ..model_privacy import PRIVACY_MESSAGE, sources_match
from ..models import Document, Fragment, IngestionRun, Patient
from .model_session import ClinicalCall
from .patient_lookup import require_patient

router = APIRouter(prefix="/api/patients/{code}", tags=["Сверка контекста"])


@router.get("/context-links")
def automatic_links(code: str, db: Database):
    return current_links(db, require_patient(db, code))


class LinkDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["confirmed", "rejected"] | None
    revision: str = Field(min_length=1, max_length=128)


@router.post("/context-links/{link_id}/decision")
def review_link(code: str, link_id: str, body: LinkDecision, db: Database):
    patient = require_patient(db, code)
    try:
        return decide(db, patient, link_id, body.revision, body.decision, db.info["actor"])
    except Changed as exc:
        raise HTTPException(409, "Связь или её основания изменились. Обновите список.") from exc


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fragment_ids: list[UUID] = Field(min_length=2, max_length=12)


def _snapshot(db, patient, ids):
    docs = text_documents(patient.id).with_only_columns(Document.id)
    rows = db.execute(
        select(Fragment, Document)
        .join(Document, Fragment.document_id == Document.id)
        .where(
            Fragment.id.in_(ids),
            Document.id.in_(docs),
            Document.data_class == patient.data_class,
        )
        .order_by(Document.doc_date.asc().nulls_last(), Document.id, Fragment.ordinal)
    ).all()
    if len(rows) != len(ids) or not sources_match(db, patient, (doc.id for _, doc in rows)):
        raise HTTPException(409, "Выберите разные фрагменты актуальных документов этой карты")
    if any(not f.text.strip() for f, _ in rows) or sum(len(f.text) for f, _ in rows) > 14000:
        raise HTTPException(422, "Выберите непустые фрагменты общей длиной до 14 000 символов")
    return {
        f"S{i}": {
            "fragment_id": str(f.id),
            "doc_id": str(doc.id),
            "start": f.start_offset,
            "text": f.text,
            "date": doc.doc_date,
            "type": doc.doc_type,
        }
        for i, (f, doc) in enumerate(rows, 1)
        if f.text == doc.text[f.start_offset : f.end_offset]
    }


@router.post("/context-links")
def assist(code: str, body: Selection, db: Database):
    patient = db.scalar(select(Patient).where(Patient.code == code))
    if not patient:
        raise HTTPException(404, "Карта не найдена")
    snapshot = _snapshot(db, patient, body.fragment_ids)
    if len(snapshot) != len(body.fragment_ids):
        raise HTTPException(409, "Позиции фрагментов изменились. Обновите карту.")
    gateway = Gateway(route_for(patient.data_class), patient.data_class)
    if not gateway.route:
        raise HTTPException(422, "Для этой карты нет разрешённого маршрута модели")
    started = datetime.now(UTC)
    patient_id = patient.id
    result = {"links": [], "discarded": 0}
    try:
        request = prompt(snapshot, patient)
        call = ClinicalCall.begin(db, patient)
        raw = gateway.complete(request, links=True)
        db.expire_all()
        current = lock_patient(db, patient_id)
        if not call.valid(db, current, gateway) or snapshot != _snapshot(db, current, body.fragment_ids):
            raise HTTPException(409)
        result = _links(raw, snapshot)
    except HTTPException:
        result["error"] = "Источники изменились. Обновите карту и выберите фрагменты заново."
    except (GatewayError, ValueError, TypeError, KeyError) as exc:
        result["error"] = (
            PRIVACY_MESSAGE
            if isinstance(exc, GatewayError) and str(exc) == "privacy"
            else "Не удалось получить проверяемый ответ. Сравните источники вручную."
        )
    db.add(
        IngestionRun(
            patient_id=patient_id,
            kind="context_assist",
            agent=db.info["actor"],
            started_at=started,
            finished_at=datetime.now(UTC),
            status="failed" if "error" in result else "done",
            report={
                "model_calls": gateway.calls,
                "count": len(result["links"]),
                "discarded": result["discarded"],
            },
        )
    )
    return result
