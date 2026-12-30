"""Чтение версий документов и исправление реквизитов."""

import uuid
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..auth.access import Database
from ..content import get_content
from ..documents import EditError, edit_document
from ..models import Document, Fragment, VocabularyEntry
from .patient_lookup import require_patient

router = APIRouter(prefix="/api")


def _labels(session: Session) -> dict[tuple[str, str], str]:
    return {(v.kind, v.code): v.label for v in session.scalars(select(VocabularyEntry))}


def _doc_summary(doc: Document, labels: dict, fragments: int | None = None) -> dict:
    return {
        "id": str(doc.id),
        "title": doc.title,
        "doc_type": doc.doc_type,
        "doc_type_label": labels.get(("document_type", doc.doc_type), doc.doc_type),
        "specialty": doc.author_specialty,
        "specialty_label": labels.get(("specialty", doc.author_specialty or ""), doc.author_specialty),
        "doc_date": doc.doc_date.isoformat() if doc.doc_date else None,
        "doc_date_precision": doc.doc_date_precision,
        "date_source": doc.date_source,
        "needs_review": doc.needs_review,
        "review_notes": doc.review_notes,
        "version": doc.version,
        "is_current": doc.is_current,
        "data_class": doc.data_class,
        "file_name": doc.source_file.file_name,
        "source_file_id": str(doc.source_file_id),
        "source_file_status": doc.source_file.status,
        "fragments": fragments,
    }


@router.get("/patients/{code}/documents")
def patient_documents(code: str, session: Database) -> list[dict]:
    patient = require_patient(session, code, include_code=True)
    labels = _labels(session)
    fragment_counts = dict(
        session.execute(
            select(Fragment.document_id, func.count())
            .join(Document, Document.id == Fragment.document_id)
            .where(Document.patient_id == patient.id, Document.is_current.is_(True))
            .group_by(Fragment.document_id)
        ).all()
    )
    docs = session.scalars(
        select(Document)
        .where(Document.patient_id == patient.id, Document.is_current.is_(True))
        .options(selectinload(Document.source_file))
        .order_by(Document.doc_date.asc().nulls_last(), Document.title)
    ).all()
    return [_doc_summary(d, labels, fragment_counts.get(d.id, 0)) for d in docs]


@router.get("/documents/{doc_id}")
def document(doc_id: uuid.UUID, session: Database, patient_code: str | None = None) -> dict:
    doc = session.scalar(
        select(Document)
        .where(Document.id == doc_id)
        .options(selectinload(Document.fragments), selectinload(Document.source_file))
    )
    if doc is None or (patient_code is not None and doc.patient.code != patient_code):
        raise HTTPException(404, "документ не найден")
    labels = _labels(session)
    versions = session.execute(
        select(Document.id, Document.version, Document.created_at, Document.is_current)
        .where(Document.patient_id == doc.patient_id, Document.logical_key == doc.logical_key)
        .order_by(Document.version)
    ).all()
    return {
        **_doc_summary(doc, labels, len(doc.fragments)),
        "text": doc.text,
        "source_start": doc.source_start,
        "source_end": doc.source_end,
        "fragments": [
            {
                "id": str(f.id),
                "ordinal": f.ordinal,
                "kind": f.kind,
                "start": f.start_offset,
                "end": f.end_offset,
                "attributes": f.attributes,
            }
            for f in doc.fragments
        ],
        "versions": [
            {"id": str(v.id), "version": v.version, "created_at": v.created_at.isoformat(), "is_current": v.is_current}
            for v in versions
        ],
    }


class DocumentPatch(BaseModel):
    """Поля, которые можно поправить вручную; не переданные поля не меняются."""

    doc_date: date | None = None
    doc_type: str | None = None
    specialty: str | None = None


@router.patch("/documents/{doc_id}")
def patch_document(doc_id: uuid.UUID, patch: DocumentPatch, session: Database) -> dict:
    changes = patch.model_dump(exclude_unset=True)
    if "doc_type" in changes and changes["doc_type"] is None:
        raise HTTPException(422, "вид документа не может быть пустым")
    try:
        doc = edit_document(session, doc_id, changes, agent=session.info["actor"], content=get_content())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except EditError as e:
        session.rollback()
        raise HTTPException(422, str(e)) from e
    session.flush()
    return document(doc.id, session)
