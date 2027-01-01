"""Выбор и блокировка карты перед загрузкой файлов."""

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..content import Content
from ..models import Patient


class IngestError(ValueError):
    pass


class UploadChanged(IngestError):
    """Состав карты изменился после выбора назначения или сверки имён."""


def aliases_revision(patient: Patient) -> str:
    """Версия списка имён без передачи самих имён в проверочном запросе."""
    data = [str(patient.id), sorted(patient.aliases)]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def get_or_create_patient(
    session: Session, code: str, data_class: str, aliases: list[str], content: Content,
    *, expected_existing: bool | None = None, expected_aliases: str | None = None,
) -> Patient:
    if data_class not in content.codes("data_class"):
        raise IngestError(f"класс данных '{data_class}' нет в справочнике")
    if not code.strip() or code != code.strip() or len(code) > 128 or code in {".", ".."} or any(
        char in "/\\" or ord(char) < 32 for char in code
    ):
        raise IngestError("укажите код пациента до 128 символов без разделителей пути")
    # Две первые загрузки одной карты могут прийти одновременно.
    if expected_existing is not True:
        created = session.scalar(
            insert(Patient).values(code=code, data_class=data_class, aliases=sorted(set(aliases)))
            .on_conflict_do_nothing(index_elements=[Patient.code]).returning(Patient.id)
        )
        if expected_existing is False and created is None:
            raise UploadChanged("Карта с таким кодом уже создана. Проверьте назначение файлов.")
    patient = session.scalars(select(Patient).where(Patient.code == code).with_for_update()
                              .execution_options(populate_existing=True)).one_or_none()
    if patient is None:
        raise UploadChanged("Выбранная карта больше недоступна. Обновите список карт.")
    if expected_aliases is not None and aliases_revision(patient) != expected_aliases:
        raise UploadChanged("Имена в карте изменились. Сверьте заново, чьи ответы брать из таблицы.")
    if patient.data_class != data_class:
        raise IngestError(
            f"пациент {code} уже хранится с классом данных '{patient.data_class}', "
            f"а файлы пришли как '{data_class}'"
        )
    merged = sorted(set(patient.aliases) | set(aliases))
    if merged != patient.aliases:
        patient.aliases = merged
    return patient
