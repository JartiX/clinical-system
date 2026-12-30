"""Загрузка, предварительная проверка и управление файлами пациента."""

import uuid
import zipfile
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.access import Database, clinical_report
from ..content import ContentError, get_content
from ..deidentification.masking import verify_package
from ..files import FileActionError, delete_file, list_files, restore_file, retract_file
from ..ingest.destination import IngestError, UploadChanged
from ..ingest.pipeline import ingest_files
from ..ingest.questionnaires import table_names
from ..ingest.source_files import IncomingFile, find_name_conflicts, upload_revision
from ..models import Patient

router = APIRouter(prefix="/api")


class FileFingerprint(BaseModel):
    name: str
    sha256: str


class FilesCheck(BaseModel):
    files: list[FileFingerprint]
    expected_existing: bool | None = None


@router.post("/patients/{code}/files/check")
def check_files(code: str, body: FilesCheck, session: Database) -> dict:
    """Перед загрузкой: какие файлы совпадают по имени с уже загруженными, но отличаются содержимым."""
    patient_id = session.scalar(select(Patient.id).where(Patient.code == code).with_for_update())
    if body.expected_existing is not None and body.expected_existing != (patient_id is not None):
        raise HTTPException(409, "Список карт изменился. Проверьте код пациента и назначение файлов.")
    files = [(f.name, f.sha256) for f in body.files]
    return {"conflicts": find_name_conflicts(session, code, files), "revision": upload_revision(session, code, files)}


@router.post("/tables/names")
def table_names_preview(
    files: Annotated[list[UploadFile], File(description="файлы для загрузки; учитываются только таблицы опросников")],
    data_class: Annotated[str, Form()],
) -> dict:
    """Перед загрузкой: имена из колонки имени в таблицах, чтобы выбрать пациента, не открывая таблицу."""
    if data_class != "synthetic":
        raise HTTPException(422, "Предпросмотр имён разрешён только для синтетических таблиц")
    content = get_content()
    result = []
    for f in files:
        name = f.filename or "без_имени"
        rule = content.match_file(name)
        if rule is None or rule.splitter != "table":
            continue
        entry = {"file": name, "has_name_column": False, "names": [], "unnamed_rows": 0, "error": None}
        try:
            found = table_names(name, f.file.read(), content)
        except (ValueError, OSError, KeyError, zipfile.BadZipFile) as e:  # битая таблица — только предупреждение
            entry["error"] = f"не удалось прочитать таблицу: {e}"
        else:
            entry |= {
                "has_name_column": found.has_name_column,
                "names": [{"name": n, "rows": c} for n, c in found.names],
                "unnamed_rows": found.unnamed_rows,
            }
        result.append(entry)
    return {"tables": result}


@router.post("/patients/{code}/files")
def upload_files(
    code: str,
    session: Database,
    files: Annotated[list[UploadFile], File(description="файлы пациента")],
    data_class: Annotated[str, Form()],
    expected_existing: Annotated[bool | None, Form()] = None,
    checked_revision: Annotated[str | None, Form(pattern="^[a-f0-9]{64}$")] = None,
    expected_aliases: Annotated[str | None, Form(pattern="^[a-f0-9]{64}$")] = None,
    privacy_approval: Annotated[str | None, Form()] = None,
    aliases: Annotated[list[str] | None, Form(description="имена пациента в опросниках, по одному в поле")] = None,
    separate: Annotated[list[str] | None, Form(description="файлы, которые сохранить отдельно при совпадении имени")] = None,
) -> dict:
    if data_class not in {"synthetic", "deidentified"}:
        raise HTTPException(422, "Обработайте персональные данные локально до загрузки")
    if session.info["account"].role == "expert" and data_class != "synthetic":
        raise HTTPException(403, "Эксперту доступны только синтетические данные")
    incoming = [IncomingFile(f.filename or "без_имени", f.file.read()) for f in files]
    if len({item.name for item in incoming}) != len(incoming):
        raise HTTPException(422, "В одной загрузке имена файлов должны различаться. Загрузите их по очереди.")
    if data_class == "deidentified":
        if not privacy_approval or aliases or separate:
            raise HTTPException(422, "Нужен подтверждённый пакет без дополнительных имён")
        try:
            verify_package(code, [(f.name, f.data) for f in incoming], privacy_approval)
        except ValueError as exc:
            raise HTTPException(422, "Пакет не прошёл проверку. Подготовьте его заново.") from exc
    try:
        run = ingest_files(
            session,
            code,
            incoming,
            data_class=data_class,
            aliases=[a.strip() for a in (aliases or []) if a.strip()],
            agent=session.info["actor"],
            content=get_content(),
            separate=set(separate or ()),
            background=True,
            expected_existing=expected_existing,
            checked_revision=checked_revision,
            expected_aliases=expected_aliases,
        )
    except UploadChanged as e:
        session.rollback()
        raise HTTPException(409, str(e)) from e
    except (IngestError, ContentError) as e:
        session.rollback()
        raise HTTPException(422, str(e)) from e
    if run.id is None:
        return {"run_id": None, "report": clinical_report(run.report)}
    session.info["object_id"] = run.patient_id
    if privacy_approval and data_class == "deidentified":
        run.report = {**run.report, "privacy_approved": True}
    session.flush()
    return {"run_id": str(run.id), "report": clinical_report(run.report)}


@router.get("/patients/{code}/files")
def patient_files(code: str, session: Database) -> list[dict]:
    try:
        return list_files(session, code)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


class RetractBody(BaseModel):
    reason: str


class DeleteBody(BaseModel):
    reason: str
    confirm_name: str


def _file_action(session: Session, action):
    try:
        result = action()
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except FileActionError as e:
        session.rollback()
        raise HTTPException(422, str(e)) from e
    session.flush()
    return result


@router.post("/files/{file_id}/retract")
def retract(file_id: uuid.UUID, body: RetractBody, session: Database) -> dict:
    sf = _file_action(session, lambda: retract_file(session, file_id, body.reason, agent=session.info["actor"]))
    return {"id": str(sf.id), "status": sf.status}


@router.post("/files/{file_id}/restore")
def restore(file_id: uuid.UUID, session: Database) -> dict:
    sf = _file_action(session, lambda: restore_file(session, file_id, agent=session.info["actor"]))
    return {"id": str(sf.id), "status": sf.status}


@router.post("/files/{file_id}/delete")
def remove(file_id: uuid.UUID, body: DeleteBody, session: Database) -> dict:
    return _file_action(session, lambda: delete_file(session, file_id, body.reason, body.confirm_name, agent=session.info["actor"]))
