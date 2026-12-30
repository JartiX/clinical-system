"""Хранение версий документов и привязанных к их фрагментам результатов анкет."""

import uuid

from sqlalchemy import select, true
from sqlalchemy.orm import Session

from ..content import Content
from ..models import (
    Document,
    Fact,
    FactSource,
    Fragment,
    IngestionRun,
    Patient,
    SourceFile,
)
from .drafts import DocumentDraft, MeasurementDraft


def _versions[T: (Document, Fact)](
    session: Session, model: type[T], patient_id: uuid.UUID, logical_key: str,
) -> tuple[T | None, T | None]:
    """Архив определяет следующий номер, действующая версия — что именно заменяется."""
    versions = select(model).where(model.patient_id == patient_id, model.logical_key == logical_key)
    latest = session.scalar(versions.order_by(model.version.desc()).limit(1))
    # После возврата файла действующая версия может быть старше последней.
    current = latest if not latest or latest.is_current else session.scalar(versions.where(model.is_current))
    return latest, current


def _same_document(doc: Document, draft: DocumentDraft) -> bool:
    return (
        doc.text == draft.text
        and doc.doc_type == draft.doc_type
        and doc.author_specialty == draft.specialty
        and doc.doc_date == draft.doc_date
        and doc.title == draft.title
    )


def _persist_version(
    session: Session, patient: Patient, source: SourceFile, run: IngestionRun, draft: DocumentDraft
) -> tuple[Document, str]:
    latest, prev = _versions(session, Document, patient.id, draft.logical_key)
    if prev is not None and _same_document(prev, draft):
        return prev, "unchanged"

    doc = Document(
        id=uuid.uuid4(),
        patient_id=patient.id,
        source_file_id=source.id,
        ingestion_run_id=run.id,
        logical_key=draft.logical_key,
        version=latest.version + 1 if latest else 1,
        is_current=True,
        supersedes_id=(prev or latest).id if latest else None,
        doc_type=draft.doc_type,
        author_specialty=draft.specialty,
        title=draft.title,
        doc_date=draft.doc_date,
        doc_date_precision=draft.doc_date_precision,
        date_source=draft.date_source,
        needs_review=bool(draft.notes),
        review_notes=draft.notes,
        text=draft.text,
        source_start=draft.source_start,
        source_end=draft.source_end,
        data_class=patient.data_class,
    )
    for ordinal, f in enumerate(draft.fragments):
        doc.fragments.append(
            Fragment(
                id=uuid.uuid4(),
                ordinal=ordinal,
                kind=f.kind,
                text=draft.text[f.start : f.end],
                start_offset=f.start,
                end_offset=f.end,
                attributes=f.attributes,
            )
        )
    if prev is not None:
        prev.is_current = False
        session.flush()
    session.add(doc)
    session.flush()
    return doc, "new_version" if latest else "created"


def _measurement_value(m: MeasurementDraft, content: Content) -> dict:
    inst = content.instruments[m.result.code]
    return {
        "instrument": inst.code,
        "instrument_version": getattr(inst, "version", 1),
        "instrument_name": inst.name,
        "answer_scale": inst.answer_scale,
        "items": [
            {"no": a.item_no, "text": a.header, "answer": a.answer, "score": a.score}
            for a in m.result.answers
        ],
        "total": m.result.total,
        "stated_total": m.result.stated_total,
        "complete": m.result.complete,
        "demo_domains": m.result.demo_domains,
        **({"demo_total": m.result.demo_total} if m.result.demo_total is not None else {}),
        "issues": m.result.issues,
        "timestamp": m.timestamp.isoformat() if m.timestamp else None,
    }


def _save_measurements(
    session: Session, patient: Patient, run: IngestionRun, doc: Document, draft: DocumentDraft, content: Content
) -> int:
    """Измерения шкал записываются фактами со статусом «измерено» и ссылкой на строку таблицы."""
    saved = 0
    for m in draft.measurements:
        fragment = doc.fragments[m.fragment_ordinal]
        latest, prev = _versions(session, Fact, patient.id, m.logical_key)
        inst = content.instruments[m.result.code]
        day = m.timestamp.date() if m.timestamp else None
        fact = Fact(
            id=uuid.uuid4(),
            patient_id=patient.id,
            ingestion_run_id=run.id,
            logical_key=m.logical_key,
            version=latest.version + 1 if latest else 1,
            supersedes_id=(prev or latest).id if latest else None,
            fact_type="measurement",
            code=inst.loinc_total or inst.code,
            value=_measurement_value(m, content),
            occurred_start=day,
            occurred_end=day,
            occurred_precision="day" if day else "unknown",
            known_at=day,
            epistemic_status="measured",
            confirmation_status="unconfirmed",
            data_class=patient.data_class,
            created_by=run.agent,
        )
        fact.sources.append(
            FactSource(
                id=uuid.uuid4(),
                fragment_id=fragment.id,
                quote_start=fragment.start_offset,
                quote_end=fragment.end_offset,
                quote=fragment.text,
            )
        )
        if prev is not None:
            prev.is_current = False
            session.flush()
        session.add(fact)
        saved += 1
    session.flush()
    return saved


def retire_missing(
    session: Session, patient: Patient, file_name: str, keep: set[str]
) -> list[str]:
    """Документы, которых нет в новой версии файла, перестают быть текущими."""
    stale = session.scalars(
        select(Document)
        .join(SourceFile, Document.source_file_id == SourceFile.id)
        .where(
            Document.patient_id == patient.id,
            Document.is_current.is_(True),
            SourceFile.file_name == file_name,
            Document.logical_key.not_in(keep) if keep else true(),
        )
    ).all()
    for doc in stale:
        doc.is_current = False
    return [d.logical_key for d in stale]


def save_document(
    session: Session, patient: Patient, source: SourceFile, run: IngestionRun, draft: DocumentDraft, content: Content,
) -> dict:
    """Вернуть запись для отчёта, сохранив измерения только при новой версии."""
    doc, action = _persist_version(session, patient, source, run, draft)
    measurements = 0
    if action != "unchanged":
        measurements = _save_measurements(session, patient, run, doc, draft, content)
    return {
        "id": str(doc.id),
        "title": doc.title,
        "doc_type": doc.doc_type,
        "date": doc.doc_date.isoformat() if doc.doc_date else None,
        "action": action,
        "version": doc.version,
        "fragments": len(draft.fragments),
        "measurements": measurements,
        "notes": draft.notes,
    }
