"""Предпросмотр привязан к пользователю, маршруту, данным и версии оснований."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..model_gateway import Route, route_revision
from ..models import AssistantRequest, Patient

LIFETIME = timedelta(minutes=10)


class Changed(ValueError):
    """За время просмотра изменились данные или истёк срок подтверждения."""


def digest(*values) -> str:
    raw = json.dumps(values, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def signature(route: Route, patient: Patient, *values) -> str:
    return digest(route_revision(route), patient.id, patient.data_class, *values)


def issue(db: Session, patient: Patient, route: Route, fingerprint: str) -> dict:
    db.execute(delete(AssistantRequest).where(AssistantRequest.created_at < datetime.now(UTC) - LIFETIME))
    plan = AssistantRequest(
        patient_id=patient.id,
        actor_id=db.info["account_id"],
        digest=digest(fingerprint, db.info["session_digest"]),
    )
    db.add(plan)
    db.flush()
    return {"token": str(plan.id), "route": "local" if route.local else "synthetic"}


def consume(db: Session, token: UUID, patient: Patient, fingerprint: str) -> None:
    # DELETE ... RETURNING исключает повтор при параллельной отправке из двух вкладок.
    found = db.scalar(
        delete(AssistantRequest)
        .where(
            AssistantRequest.id == token,
            AssistantRequest.actor_id == db.info["account_id"],
            AssistantRequest.patient_id == patient.id,
            AssistantRequest.digest == digest(fingerprint, db.info["session_digest"]),
            AssistantRequest.created_at >= datetime.now(UTC) - LIFETIME,
        )
        .returning(AssistantRequest.id)
    )
    if found is None:
        raise Changed()
    # Даже если после отправки процесс остановится, подтверждение уже использовано.
    # До этого места транзакция только проверила сеанс и удалила одно подтверждение.
    db.commit()
