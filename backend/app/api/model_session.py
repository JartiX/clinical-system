"""Проверка прав и назначения запроса при долгом ожидании ответа."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from ..auth.access import clinical_session_active
from ..model_gateway import Gateway, route_for
from ..models import Patient


@dataclass(frozen=True)
class ClinicalCall:
    patient_id: UUID
    code: str
    aliases: tuple[str, ...]

    @classmethod
    def begin(cls, db: Session, patient: Patient) -> "ClinicalCall":
        # На этом шаге только прочитаны основания и обновлена активность.
        # Во время ожидания врач должен иметь возможность завершить сеанс.
        state = cls(patient.id, patient.code, tuple(patient.aliases))
        db.commit()
        return state

    def valid(self, db: Session, current: Patient, gateway: Gateway) -> bool:
        return (
            current.id == self.patient_id
            and current.code == self.code
            and current.data_class == gateway.data_class
            and tuple(current.aliases) == self.aliases
            and route_for(current.data_class) == gateway.route
            and clinical_session_active(db, current)
        )
