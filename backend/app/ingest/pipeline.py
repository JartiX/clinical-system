"""Приём файлов пациента в хранилище.

Повторная загрузка того же файла ничего не меняет. Изменённый файл даёт новые
версии только тех документов, текст или сведения которых поменялись; прежние
версии остаются в истории.
"""

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..content import Content, get_content
from ..document_rules import with_document_rules
from ..extraction.jobs import enqueue
from ..extraction.pipeline import refresh
from ..instruments import with_instruments
from ..models import Document, Fact, FactSource, Fragment, IngestionRun, Patient
from .destination import UploadChanged, get_or_create_patient
from .document_versions import retire_missing, save_document
from .drafts import FileDraft
from .source_files import IncomingFile, prepare_file, save_source, upload_revision


def _file_report(draft: FileDraft) -> dict:
    return {
        "file": draft.file_name,
        "splitter": draft.splitter,
        "status": "processed",
        "documents": [],
        "issues": list(draft.issues),
        "unmapped_columns": draft.unmapped_columns,
        "skipped_rows": draft.skipped_rows,
        "retired": [],
    }


def _ingest_file(
    session: Session, patient: Patient, run: IngestionRun, incoming: IncomingFile,
    sha: str, content: Content, separate: bool,
) -> dict:
    draft, issues = prepare_file(session, patient, incoming, sha, content, separate)
    if draft is None:
        return {"file": incoming.name, "status": "unchanged", "documents": [], "issues": issues}

    report = _file_report(draft)
    report["issues"].extend(issues)
    if not draft.documents:
        report["status"] = "skipped"
        return report

    source = save_source(session, patient, run, incoming, draft, sha)
    report["documents"] = [
        save_document(session, patient, source, run, doc, content) for doc in draft.documents
    ]
    report["retired"] = retire_missing(session, patient, draft.file_name, {d.logical_key for d in draft.documents})
    if draft.file_name != incoming.name:
        report["renamed_from"] = incoming.name
    return report


def _summary(patient: Patient, reports: list[dict]) -> dict:
    actions = [d["action"] for r in reports for d in r["documents"]]
    return {
        "patient": patient.code,
        "files": reports,
        "totals": {
            "files": len(reports),
            "files_unchanged": sum(r["status"] == "unchanged" for r in reports),
            "files_skipped": sum(r["status"] == "skipped" for r in reports),
            "documents_created": actions.count("created"),
            "documents_new_version": actions.count("new_version"),
            "documents_unchanged": actions.count("unchanged"),
            "measurements": sum(d["measurements"] for r in reports for d in r["documents"]),
            "needs_review": sum(bool(d["notes"]) for r in reports for d in r["documents"]),
        },
    }


def _synchronize_facts(session: Session, patient: Patient, background: bool) -> None:
    # Заменённый документ не должен оставаться видимым источником, пока очередь занята.
    stale = select(Fragment.id).join(Document).where(
        Document.patient_id == patient.id, Document.is_current.is_(False)
    )
    outdated = session.scalars(select(Fact).where(
        Fact.patient_id == patient.id, Fact.is_current.is_(True),
        Fact.sources.any(FactSource.fragment_id.in_(stale))
    )).all()
    for fact in outdated:
        # Составные факты с оставшимися источниками согласуем сразу.
        if len(fact.sources) == 1:
            fact.is_current = False
    session.flush()
    if background and not any(len(f.sources) > 1 for f in outdated):
        enqueue(session, patient)
    else:
        refresh(session, patient.id)


def ingest_files(
    session: Session,
    patient_code: str,
    files: list[IncomingFile],
    *,
    data_class: str,
    aliases: list[str] | None = None,
    agent: str = "ingest",
    content: Content | None = None,
    separate: set[str] | None = None,
    background: bool = False,
    expected_existing: bool | None = None,
    checked_revision: str | None = None,
    expected_aliases: str | None = None,
) -> IngestionRun:
    """separate — имена файлов, которые при совпадении имени сохраняются отдельным
    документом, а не новой версией прежнего."""
    content = content or get_content()
    content = with_document_rules(session, content)
    content = with_instruments(session, content)
    separate = separate or set()
    aliases = aliases or []
    batch = session.begin_nested()
    patient = get_or_create_patient(
        session, patient_code, data_class, aliases, content,
        expected_existing=expected_existing, expected_aliases=expected_aliases,
    )
    inputs = [(item, hashlib.sha256(item.data).hexdigest()) for item in files]
    if checked_revision is not None:
        current = upload_revision(session, patient_code, [(item.name, sha) for item, sha in inputs])
        if current != checked_revision:
            raise UploadChanged("Файлы в карте изменились. Повторите проверку совпадающих имён.")

    run = IngestionRun(id=uuid.uuid4(), patient_id=patient.id, agent=agent, status="running")
    session.add(run)
    session.flush()
    reports = [
        _ingest_file(session, patient, run, item, sha, content, item.name in separate)
        for item, sha in sorted(inputs, key=lambda pair: pair[0].name)
    ]
    run.report = _summary(patient, reports)
    run.status = "done"
    run.finished_at = datetime.now(UTC)
    if not reports or all(r["status"] == "skipped" for r in reports):
        # Отчёт вернём пользователю, но пустую карту и ошибочные псевдонимы не сохраняем.
        report = run.report
        batch.rollback()
        return IngestionRun(status="done", report=report)
    batch.commit()
    session.flush()
    totals = run.report["totals"]
    if totals["documents_created"] or totals["documents_new_version"] or any(r.get("retired") for r in reports):
        _synchronize_facts(session, patient, background)
    return run


def ingest_folder(
    session: Session,
    folder: Path,
    patient_code: str | None = None,
    *,
    data_class: str,
    aliases: list[str] | None = None,
    agent: str = "cli",
    content: Content | None = None,
) -> IngestionRun:
    files = [
        IncomingFile(p.name, p.read_bytes())
        for p in sorted(folder.iterdir())
        if p.is_file() and not p.name.startswith((".", "~$"))
    ]
    return ingest_files(
        session,
        patient_code or folder.name,
        files,
        data_class=data_class,
        aliases=aliases,
        agent=agent,
        content=content,
    )
