"""Запросы к фактам и представление их источников для чтения."""

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..models import Document, Fact, FactSource, Fragment
from .evidence import evidence, fact_key, nested_quotes, source_key
from .reconciliation import matching_decision, reconcile
from .versions import (
    StaleFact,
    check_transition,
    is_text_fact,
    latest_facts,
    lock_patient,
    restored_facts,
    review_fact,
    save_version,
)

__all__ = [
    "StaleFact",
    "as_dict",
    "check_transition",
    "evidence",
    "fact_key",
    "is_text_fact",
    "latest_facts",
    "load_facts",
    "lock_patient",
    "matching_decision",
    "nested_quotes",
    "reconcile",
    "restored_facts",
    "review_fact",
    "save_version",
    "source_key",
    "text_documents",
]


def load_facts(session, patient_id, *, key=None):
    query = select(Fact).where(
        Fact.patient_id == patient_id,
        Fact.logical_key.startswith("extracted:"),
        Fact.value.has_key("source_method"),
    )
    if key is not None:
        query = query.where(Fact.logical_key == key).order_by(Fact.version.desc())
    else:
        query = query.where(Fact.is_current.is_(True)).order_by(
            Fact.occurred_start.asc().nulls_last(), Fact.id
        )
    return list(
        session.scalars(
            query.options(
                selectinload(Fact.sources).selectinload(FactSource.fragment).selectinload(Fragment.document)
            )
        )
    )


def _context(text: str, start: int, end: int) -> tuple[str, str]:
    """Дословное окружение с границами между словами, максимум по 80 символов."""
    left, right = max(0, start - 80), min(len(text), end + 80)
    if left:
        while left < start and not text[left - 1].isspace() and not text[left].isspace():
            left += 1
    if right < len(text):
        while right > end and not text[right - 1].isspace() and not text[right].isspace():
            right -= 1
    return text[left:start], text[end:right]


def as_dict(fact: Fact) -> dict:
    sources = []
    for src in fact.sources:
        doc = src.fragment.document
        a, b = src.quote_start, src.quote_end
        before, after = _context(doc.text, a, b)
        sources.append(
            {
                "doc_id": str(doc.id),
                "title": doc.title,
                "doc_date": doc.doc_date.isoformat() if doc.doc_date else None,
                "quote": src.quote,
                "before": before,
                "after": after,
                "start": a,
                "end": b,
                "fragment_id": str(src.fragment_id),
            }
        )
    sources.sort(key=lambda s: (s["doc_date"] or "", s["doc_id"], s["start"]))
    return {
        **fact.value,
        "id": str(fact.id),
        "status": fact.confirmation_status,
        "version": fact.version,
        "sources": sources,
        "created_at": fact.created_at.isoformat(),
        "start": fact.value.get("measurement_position", sources[0]["start"] if sources else 0),
    }


def text_documents(patient_id):
    return (
        select(Document)
        .where(
            Document.patient_id == patient_id,
            Document.is_current.is_(True),
            Document.date_source != "table",
            # В ранних версиях у таблицы без отметок времени источник даты был «none».
            ~Document.fragments.any(Fragment.kind == "table_row"),
        )
        .order_by(Document.doc_date.asc().nulls_last(), Document.id)
    )
