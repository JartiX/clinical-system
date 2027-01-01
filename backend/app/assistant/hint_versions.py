"""Перенос подсказок между версиями фактов и документов."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import AssistantHint, Document, Fact
from . import hint_resolution as resolution


def follow_versions(db: Session, replacements: dict[uuid.UUID, Fact]):
    """Оставить нерешённое расхождение у новой версии с той же цитатой."""
    if not replacements:
        return
    rows = db.execute(
        select(AssistantHint, Document)
        .join(Document, Document.id == AssistantHint.document_id)
        .where(AssistantHint.fact_id.in_(replacements), AssistantHint.decision.is_(None), Document.is_current)
        .options(selectinload(Document.fragments))
    )
    for hint, doc in rows:
        current = replacements[hint.fact_id]
        proposal = hint.proposal
        display = resolution.subject_view(doc, proposal)
        if not resolution.new_information(display, current) and (
            not display.get("_subject_evidence") or resolution.covered(doc, display, current)
        ):
            continue
        fragments = {part.id for part in doc.fragments}
        if any(s.fragment_id in fragments and s.quote_start < proposal["end"] and s.quote_end > proposal["start"]
               for s in current.sources):
            hint.fact_id = current.id
            hint.digest = resolution.identity(hint.kind, current.id, proposal)


def move_hints(db: Session, original, current, fact_ids):
    """Правка специальности не меняет текст, координаты и решения по подсказкам."""
    for hint in db.scalars(select(AssistantHint).where(AssistantHint.document_id == original)):
        if hint.fact_id and hint.fact_id not in fact_ids:
            continue
        hint.document_id = current
        if hint.fact_id:
            hint.fact_id = fact_ids[hint.fact_id]
            hint.digest = resolution.identity(hint.kind, hint.fact_id, hint.proposal)
