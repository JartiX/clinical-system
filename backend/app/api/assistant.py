"""Врач сам выбирает материал и подтверждает ровно один разбор."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from ..assistant import fragments, hints, review
from ..assistant.grouping import MAX_REVIEW_FACTS
from ..assistant.plans import Changed, consume, issue, signature
from ..auth.access import Database, clinical_session_active
from ..extraction.catalog import active_catalog, relevant_revision
from ..extraction.model import model_candidates
from ..extraction.term_discovery import TermDiscovery
from ..extraction.windows import SIZE
from ..facts.repository import latest_facts, lock_patient
from ..model_gateway import Gateway, GatewayError, route_for
from ..model_privacy import PRIVACY_MESSAGE
from ..models import IngestionRun
from .patient_lookup import require_patient

router = APIRouter(prefix="/api/patients/{code}", tags=["Помощник"])
STALE = "Данные или способ обработки изменились, либо подтверждение уже использовано. Проверьте выбор заново."
ERRORS = {
    "privacy": PRIVACY_MESSAGE,
    "blocked": "Для этой карты нет доступной модели. Можно продолжить проверку вручную.",
    "invalid_response": "Ответ модели не прошёл проверку формата.",
    "refused": "Шлюз отклонил запрос.",
}


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool = False
    token: UUID | None = None

    @model_validator(mode="after")
    def consistent(self):
        if self.confirmed != (self.token is not None):
            raise ValueError("Подтвердите проверенный состав данных")
        return self


class Excerpt(Confirmation):
    omissions: StrictBool = False
    version: int = Field(strict=True, gt=0)
    start: int = Field(strict=True, ge=0)
    end: int = Field(strict=True, gt=0)
    quote: str = Field(min_length=1, max_length=SIZE)


class Selection(Confirmation):
    task: review.Task
    fact_ids: list[UUID] = Field(min_length=1, max_length=MAX_REVIEW_FACTS)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.fact_ids)) != len(self.fact_ids):
            raise ValueError("Факты повторяются")
        return self


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["dismiss", "add", "patient", "other", "manual", "restore"]
    revision: str | None = Field(default=None, min_length=64, max_length=64)
    confirmed_advice: StrictBool = False


def _process(db, patient, body, prepare, kind):
    route = route_for(patient.data_class)
    if not route and (body.confirmed or kind == "fragment_assist"):
        raise HTTPException(409, ERRORS["blocked"])
    try:
        plan = prepare(patient)
        if not body.confirmed:
            if kind == "fragment_assist":
                fields = plan.preview()
            else:
                fields = {
                    "records": plan.records,
                    "observations": plan.observations(),
                    "option_count": len(plan.options),
                }
            if not route or (kind == "fact_assist" and len(plan.options) < 2):
                return {"token": None, "route": None, **fields}
            return {**issue(db, patient, route, signature(route, patient, kind, plan.fingerprint)), **fields}
        fingerprint = signature(route, patient, kind, plan.fingerprint)
        consume(db, body.token, patient, fingerprint)
    except Changed as exc:
        raise HTTPException(409, STALE) from exc
    except GatewayError as exc:
        raise HTTPException(422, ERRORS.get(str(exc), PRIVACY_MESSAGE)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    patient_id, patient_code = patient.id, patient.code
    started = datetime.now(UTC)
    gateway = Gateway(route, patient.data_class)
    result = {"ids": [], "count": 0} if kind == "fragment_assist" else {"findings": []}
    result["discarded"] = 0
    try:
        db.expire_all()
        if not clinical_session_active(db, patient) or patient.code != patient_code:
            raise Changed()
        # Подтверждение уже зафиксировано. Повторно читаем основания в новой транзакции.
        plan = prepare(patient)
        if signature(route, patient, kind, plan.fingerprint) != fingerprint:
            raise Changed()
        if kind == "fragment_assist":
            with active_catalog(db):
                if plan.catalog != relevant_revision(plan.preview()["context"]):
                    raise Changed()
                discovery = TermDiscovery(plan.document)
                items, rejected = model_candidates(
                    plan.document, gateway, focus=plan.window, discovery=discovery, omissions=body.omissions,
                )
                items = [*items, *discovery.remaining(items)]
        else:
            response = gateway.complete(plan.prompt(), review=True)
        # Не держим блокировку карты во время сетевого вызова. Любое изменение оснований
        # делает ответ непригодным, включая замену текста, пересмотр и отзыв источника.
        db.expire_all()
        current = lock_patient(db, patient_id)
        if (
            current.data_class != gateway.data_class
            or current.code != patient_code
            or not clinical_session_active(db, current)
        ):
            raise Changed()
        current_plan = prepare(current)
        if (
            route != route_for(current.data_class)
            or signature(route, current, kind, current_plan.fingerprint) != fingerprint
        ):
            raise Changed()
        if kind == "fragment_assist":
            with active_catalog(db):
                if current_plan.catalog != relevant_revision(current_plan.preview()["context"]):
                    raise Changed()
                collected = hints.collect(
                    db,
                    current_plan.document,
                    [item for item in items if plan.includes(item)],
                    latest_facts(db, current),
                    focused=True,
                )
            result["ids"] = hints.visible_ids(db, current, collected)
            result["count"] = len(result["ids"])
            result["discarded"] = rejected
        else:
            result["findings"], result["discarded"] = plan.verify(response)
    except GatewayError as exc:
        result["error"] = ERRORS.get(str(exc), "Шлюз модели временно недоступен.")
    except ValueError:
        result["error"] = STALE
    db.add(
        IngestionRun(
            patient_id=patient_id,
            kind=kind,
            agent=db.info["actor"],
            started_at=started,
            finished_at=datetime.now(UTC),
            status="failed" if "error" in result else "done",
            report={
                "model_calls": gateway.calls,
                "count": len(result.get("ids", result.get("findings", []))),
                "discarded": result["discarded"],
            },
        )
    )
    return result


@router.post("/documents/{doc_id}/assist")
def assist(code: str, doc_id: UUID, body: Excerpt, db: Database):
    def prepare(patient):
        with active_catalog(db):
            return fragments.prepare(
                db, patient, doc_id, body.version, body.start, body.end, body.quote, omissions=body.omissions,
            )

    return _process(db, require_patient(db, code), body, prepare, "fragment_assist")


@router.post("/assistant/review")
def compare(code: str, body: Selection, db: Database):
    def prepare(patient):
        return review.prepare(db, patient, body.task, body.fact_ids)

    return _process(db, require_patient(db, code), body, prepare, "fact_assist")


@router.get("/assistant/hints")
def pending(code: str, db: Database):
    return hints.pending(db, require_patient(db, code))


@router.post("/assistant/hints/{hint_id}")
def decide(code: str, hint_id: UUID, body: Decision, db: Database):
    try:
        return hints.decide(
            db, require_patient(db, code), hint_id, body.decision, body.revision,
            confirmed_advice=body.confirmed_advice,
        )
    except Changed as exc:
        raise HTTPException(409, "Подсказка устарела или уже разобрана. Обновите список.") from exc
