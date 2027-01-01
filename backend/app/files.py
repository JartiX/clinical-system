"""Исходные файлы пациента: список, отзыв, возврат и безвозвратное удаление.

Отзыв убирает из текущих всё, что получено из файла (документы и факты), но
ничего не стирает: отозванный файл можно вернуть. Удаление стирает файл и всё
полученное из него — для данных, которые вообще не должны были попасть в карту
(например, файл другого человека). В обоих случаях остаётся запись действия.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .extraction.pipeline import refresh
from .facts.repository import lock_patient
from .models import (
    Document,
    Fact,
    FactSource,
    Fragment,
    IngestionRun,
    Patient,
    SourceFile,
)


class FileActionError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def _get(session: Session, file_id: uuid.UUID) -> SourceFile:
    owner = session.scalar(select(SourceFile.patient_id).where(SourceFile.id == file_id))
    if owner:
        lock_patient(session, owner)
    sf = session.get(SourceFile, file_id, populate_existing=True)
    if sf is None:
        raise LookupError("файл не найден")
    return sf


def _activity(session: Session, sf: SourceFile, kind: str, agent: str, report: dict) -> IngestionRun:
    run = IngestionRun(
        id=uuid.uuid4(),
        patient_id=sf.patient_id,
        kind=kind,
        agent=agent,
        status="done",
        finished_at=_now(),
        report={"file_id": str(sf.id), "file": sf.file_name, **report},
    )
    session.add(run)
    session.flush()
    return run


def list_files(session: Session, patient_code: str) -> list[dict]:
    patient = session.scalar(select(Patient).where(Patient.code == patient_code))
    if patient is None:
        raise LookupError(f"пациент {patient_code} не найден")
    files = session.scalars(
        select(SourceFile).where(SourceFile.patient_id == patient.id).order_by(SourceFile.received_at.desc())
    ).all()
    docs = dict(
        session.execute(
            select(Document.source_file_id, func.count(func.distinct(Document.logical_key)))
            .where(Document.patient_id == patient.id)
            .group_by(Document.source_file_id)
        ).all()
    )
    current = dict(
        session.execute(
            select(Document.source_file_id, func.count())
            .where(Document.patient_id == patient.id, Document.is_current.is_(True))
            .group_by(Document.source_file_id)
        ).all()
    )
    facts = dict(
        session.execute(
            select(Document.source_file_id, func.count(func.distinct(Fact.id)))
            .join(Fragment, Fragment.document_id == Document.id)
            .join(FactSource, FactSource.fragment_id == Fragment.id)
            .join(Fact, Fact.id == FactSource.fact_id)
            .where(Document.patient_id == patient.id, Fact.is_current.is_(True))
            .group_by(Document.source_file_id)
        ).all()
    )
    return [
        {
            "id": str(f.id),
            "file_name": f.file_name,
            "media_type": f.media_type,
            "size": f.size,
            "received_at": f.received_at.isoformat(),
            "status": f.status,
            "status_reason": f.status_reason,
            "status_changed_at": f.status_changed_at.isoformat() if f.status_changed_at else None,
            "documents": docs.get(f.id, 0),
            "documents_current": current.get(f.id, 0),
            "facts_current": facts.get(f.id, 0),
        }
        for f in files
    ]


def retract_file(session: Session, file_id: uuid.UUID, reason: str, agent: str) -> SourceFile:
    sf = _get(session, file_id)
    if sf.status != "active":
        raise FileActionError("файл уже отозван")
    if not reason.strip():
        raise FileActionError("укажите причину отзыва")

    doc_ids = list(
        session.scalars(
            select(Document.id).where(Document.source_file_id == sf.id, Document.is_current.is_(True))
        )
    )
    fact_ids, text_ids = [], []
    if doc_ids:
        affected = session.execute(
            select(Fact.id, Fact.value.has_key("instrument"))
            .join(FactSource, FactSource.fact_id == Fact.id)
            .join(Fragment, Fragment.id == FactSource.fragment_id)
            .where(Fragment.document_id.in_(doc_ids), Fact.is_current.is_(True))
            .distinct()
        )
        for fact_id, instrument in affected:
            (fact_ids if instrument else text_ids).append(fact_id)

        session.execute(update(Document).where(Document.id.in_(doc_ids)).values(is_current=False))
    if fact_ids:
        session.execute(update(Fact).where(Fact.id.in_(fact_ids)).values(is_current=False))
    sf.status, sf.status_reason, sf.status_changed_at = "retracted", reason.strip(), _now()
    _activity(
        session,
        sf,
        "retract",
        agent,
        {
            "reason": reason.strip(),
            "documents": [str(i) for i in doc_ids],
            "facts": [str(i) for i in fact_ids],
            "text_facts": [str(i) for i in text_ids],
        },
    )
    session.flush()
    refresh(session, sf.patient_id)
    return sf


def restore_file(session: Session, file_id: uuid.UUID, agent: str) -> SourceFile:
    sf = _get(session, file_id)
    if sf.status != "retracted":
        raise FileActionError("файл не отозван")
    last = session.scalars(
        select(IngestionRun)
        .where(IngestionRun.kind == "retract", IngestionRun.report["file_id"].astext == str(sf.id))
        .order_by(IngestionRun.started_at.desc(), IngestionRun.finished_at.desc())
    ).first()
    report = last.report if last else {"documents": [], "facts": []}

    restored_docs, skipped = [], []
    for doc in session.scalars(select(Document).where(Document.id.in_([uuid.UUID(i) for i in report["documents"]]))):
        # если тем временем появилась другая текущая версия того же документа, её не трогаем
        taken = session.scalar(
            select(func.count()).where(
                Document.patient_id == doc.patient_id,
                Document.logical_key == doc.logical_key,
                Document.is_current.is_(True),
            )
        )
        if taken:
            skipped.append(doc.title)
            continue
        doc.is_current = True
        restored_docs.append(doc.id)
    for fact in session.scalars(select(Fact).where(Fact.id.in_([uuid.UUID(i) for i in report["facts"]]))):
        taken = session.scalar(
            select(func.count()).where(
                Fact.patient_id == fact.patient_id,
                Fact.logical_key == fact.logical_key,
                Fact.is_current.is_(True),
            )
        )
        source_restored = session.scalar(select(Fragment.id).join(FactSource, FactSource.fragment_id == Fragment.id)
                                         .where(FactSource.fact_id == fact.id, Fragment.document_id.in_(restored_docs)))
        if not taken and source_restored:
            fact.is_current = True

    sf.status, sf.status_reason, sf.status_changed_at = "active", None, _now()
    _activity(session, sf, "restore", agent, {"documents": len(restored_docs), "skipped": skipped})
    session.flush()
    restored_sources = set(session.scalars(select(Fragment.id).where(Fragment.document_id.in_(restored_docs))))
    restored_fact_ids = [uuid.UUID(i) for i in report["text_facts"]] if "text_facts" in report else None
    refresh(session, sf.patient_id, restored_sources=restored_sources, restored_fact_ids=restored_fact_ids)
    return sf


def delete_file(session: Session, file_id: uuid.UUID, reason: str, confirm_name: str, agent: str) -> dict:
    sf = _get(session, file_id)
    if confirm_name != sf.file_name:
        raise FileActionError("для подтверждения введите имя файла точно")
    if not reason.strip():
        raise FileActionError("укажите причину удаления")

    doc_ids = list(session.scalars(select(Document.id).where(Document.source_file_id == sf.id)))
    frag_ids = list(session.scalars(select(Fragment.id).where(Fragment.document_id.in_(doc_ids)))) if doc_ids else []
    touched_facts = (
        set(session.scalars(select(FactSource.fact_id).where(FactSource.fragment_id.in_(frag_ids))))
        if frag_ids
        else set()
    )

    if frag_ids:
        session.execute(delete(FactSource).where(FactSource.fragment_id.in_(frag_ids)))
    # факт удаляется, только если у него не осталось других источников
    orphan_facts = list(session.scalars(select(Fact.id).where(Fact.id.in_(touched_facts), ~Fact.sources.any())))
    # Массовое удаление не обновляет уже прочитанные коллекции цитат.
    for fid in touched_facts.difference(orphan_facts):
        fact = session.identity_map.get(session.identity_key(Fact, fid))
        if fact is not None:
            session.expire(fact, ["sources"])
    if orphan_facts:
        session.execute(update(Fact).where(Fact.supersedes_id.in_(orphan_facts)).values(supersedes_id=None))
        session.execute(delete(Fact).where(Fact.id.in_(orphan_facts)))
    if doc_ids:
        from .assistant.document_links import forget_documents

        forget_documents(session, sf.patient_id, doc_ids)
        session.execute(update(Document).where(Document.supersedes_id.in_(doc_ids)).values(supersedes_id=None))
        session.execute(delete(Fragment).where(Fragment.document_id.in_(doc_ids)))
        session.execute(delete(Document).where(Document.id.in_(doc_ids)))

    result = {"reason": reason.strip(), "documents_deleted": len(doc_ids), "facts_deleted": len(orphan_facts)}
    _activity(session, sf, "delete", agent, result)
    session.delete(sf)
    session.flush()
    refresh(session, sf.patient_id)
    return {"file": sf.file_name, **result}
