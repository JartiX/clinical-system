"""Проверка совпадений, выбор имени и запись исходных файлов."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..content import Content
from ..models import Document, IngestionRun, Patient, SourceFile
from . import readers
from .drafts import FileDraft, build_file_draft


@dataclass
class IncomingFile:
    name: str
    data: bytes


def _known_names(session: Session, patient_id) -> set[str]:
    return set(session.scalars(select(SourceFile.file_name).where(SourceFile.patient_id == patient_id)))


def _unique_name(session: Session, patient: Patient, name: str) -> str:
    """«беседа.txt» -> «беседа (2).txt», если имя уже занято."""
    known = _known_names(session, patient.id)
    if name not in known:
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while f"{stem} ({n}){suffix}" in known:
        n += 1
    return f"{stem} ({n}){suffix}"


def find_name_conflicts(session: Session, patient_code: str, files: list[tuple[str, str]]) -> list[dict]:
    """Файлы, чьё имя уже есть у пациента, а содержимое другое. files: [(имя, sha256)]."""
    patient = session.scalar(select(Patient).where(Patient.code == patient_code))
    if patient is None:
        return []
    rows = session.execute(
        select(SourceFile.file_name, SourceFile.sha256, SourceFile.received_at).where(
            SourceFile.patient_id == patient.id
        )
    ).all()
    by_name: dict[str, list] = {}
    for r in rows:
        by_name.setdefault(r.file_name, []).append(r)
    conflicts = []
    for name, sha in files:
        same_name = by_name.get(name, [])
        if same_name and all(r.sha256 != sha for r in same_name):
            latest = max(r.received_at for r in same_name)
            conflicts.append({"file": name, "existing_received_at": latest.isoformat()})
    return conflicts


def upload_revision(session: Session, code: str, files: list[tuple[str, str]]) -> str:
    """Привязать решение о совпадении имён к проверенным файлам и версиям в карте."""
    names = {name for name, _ in files}
    stored = session.execute(
        select(SourceFile.id, SourceFile.status)
        .join(Patient, Patient.id == SourceFile.patient_id)
        .where(Patient.code == code, SourceFile.file_name.in_(names))
        .order_by(SourceFile.id)
    )
    data = [code, sorted(files), [(str(key), status) for key, status in stored]]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def _matching_source(
    session: Session, matches: list[SourceFile], draft: FileDraft, separate: bool,
) -> SourceFile | None:
    """Переименование не создаёт новый визит без новой даты или явного выбора."""
    if all(item.status == "retracted" for item in matches):
        return matches[0]
    if separate:
        return None
    file_dates = {d.doc_date for d in draft.documents if d.date_source == "filename" and d.doc_date}
    if not file_dates:
        return matches[0]
    matching_dates = set(session.scalars(select(Document.source_file_id).where(
        Document.source_file_id.in_([item.id for item in matches]),
        Document.doc_date.in_(file_dates),
    )))
    return next((item for item in matches if item.id in matching_dates), None)


def prepare_file(
    session: Session, patient: Patient, incoming: IncomingFile, sha: str, content: Content, separate: bool,
) -> tuple[FileDraft | None, list[str]]:
    """Вернуть проект нового файла либо замечания к уже сохранённому источнику."""
    matches = session.scalars(
        select(SourceFile).where(SourceFile.patient_id == patient.id, SourceFile.sha256 == sha)
        .order_by(SourceFile.received_at.desc())
    ).all()
    known = next((item for item in matches if item.file_name == incoming.name), None)
    if known is None:
        name = _unique_name(session, patient, incoming.name) if separate else incoming.name
        draft = build_file_draft(name, incoming.data, content, patient.aliases)
        if not matches:
            return draft, []
        known = _matching_source(session, matches, draft, separate)
        if known is None:
            return draft, [
                f"Содержимое совпадает с файлом «{matches[0].file_name}». Имя отличается, проверьте дату и источник."
            ]

    issues = []
    if known.status == "retracted":
        issues.append(f"этот файл был отозван («{known.file_name}»): верните его во вкладке «Файлы»")
    elif known.file_name != incoming.name:
        issues.append(f"Содержимое уже есть в «{known.file_name}». Для другого визита уточните дату в имени файла.")
    return None, issues


def save_source(
    session: Session, patient: Patient, run: IngestionRun, incoming: IncomingFile, draft: FileDraft, sha: str,
) -> SourceFile:
    source = SourceFile(
        id=uuid.uuid4(),
        patient_id=patient.id,
        ingestion_run_id=run.id,
        file_name=draft.file_name,
        media_type=readers.media_type(draft.file_name),
        sha256=sha,
        size=len(incoming.data),
        content=incoming.data,
        text=draft.text if draft.splitter != "table" else None,
        data_class=patient.data_class,
    )
    session.add(source)
    session.flush()
    return source
