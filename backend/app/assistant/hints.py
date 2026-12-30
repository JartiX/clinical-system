"""Временные подсказки привязаны к версии источника и к решению врача, если оно уже есть."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..extraction.catalog import active_catalog, terms
from ..facts.repository import (
    _context,
    evidence,
    fact_key,
    latest_facts,
    lock_patient,
    save_version,
)
from ..models import AssistantHint, Document, Fact, IngestionRun, Patient, SourceFile
from . import hint_resolution as resolution
from .hint_resolution import catalog_state, related
from .plans import Changed, digest

__all__ = [
    "catalog_state", "collect", "decide", "follow_versions", "move_hints",
    "pending", "pending_count", "related",
]


def collect(
    db: Session, doc: Document, items: list[dict], existing, *, focused: bool,
    mergeable: list[tuple[dict, bool]] | None = None,
) -> list[str]:
    """При полном разборе сюда попадают только конфликт с решением или отдельное спорное место."""
    if not items:
        return []
    result = []
    seen = {}
    for hint in db.scalars(select(AssistantHint).where(AssistantHint.document_id == doc.id)):
        seen[resolution.identity(hint.kind, hint.fact_id, hint.proposal)] = hint
        # Сохранённая ранее подсказка и уточнённый вид той же цитаты
        # не должны одновременно открывать две задачи проверки.
        current = resolution.subject_view(doc, hint.proposal)
        if current != hint.proposal:
            kind = "context" if resolution.unclear(current) else "revision" if hint.fact_id else "proposal"
            seen.setdefault(resolution.identity(kind, hint.fact_id, current), hint)
    # Решение о принадлежности относится к той же фразе и тому же утверждению.
    # После подтверждения факта меняется его версия, но не предмет этого решения.
    subjects = {
        resolution.subject_identity(hint.proposal): hint.decision
        for hint in seen.values() if hint.decision in {"patient", "other"}
    }
    for raw in items:
        if not evidence(doc, raw):
            continue
        item = resolution.subject_view(doc, raw)
        payload = resolution.clinical_fields(item)
        payload.update(start=item["start"], end=item["end"])
        if context := item.get("_subject_evidence"):
            payload["_subject_evidence"] = {"start": context["start"], "end": context["end"]}
        subject = subjects.get(resolution.subject_identity(payload)) if subjects else None
        if subject == "other":
            continue
        if mergeable is not None:
            mergeable.append((item, subject == "patient"))
        if subject == "patient":
            continue
        fact = related(doc, item, existing)
        if fact:
            if not resolution.new_information(item, fact) and (
                not item.get("_subject_evidence") or resolution.covered(doc, item, fact)
            ):
                continue
            if not focused and fact.confirmation_status == "unconfirmed":
                continue
        elif not focused and not resolution.unclear(item):
            continue
        if item["fact_type"] == "diagnosis" and not fact:
            continue
        if resolution.unclear(item):
            kind = "context"
        else:
            kind = "revision" if fact else "proposal"
        fingerprint = resolution.identity(kind, fact.id if fact else None, payload)
        hint = seen.get(fingerprint)
        if not hint:
            hint = AssistantHint(
                id=uuid.uuid4(),
                document_id=doc.id,
                fact_id=fact.id if fact else None,
                digest=fingerprint,
                kind=kind,
                proposal=payload,
            )
            db.add(hint)
            seen[fingerprint] = hint
        if hint.decision is None and str(hint.id) not in result:
            result.append(str(hint.id))
    return result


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


def _query(patient: Patient, *, restoring=False):
    return (
        select(AssistantHint, Document)
        .join(Document, Document.id == AssistantHint.document_id)
        .join(SourceFile, SourceFile.id == Document.source_file_id)
        .outerjoin(Fact, Fact.id == AssistantHint.fact_id)
        .where(
            AssistantHint.decision.in_(("dismiss", "other")) if restoring else AssistantHint.decision.is_(None),
            Document.is_current,
            Document.patient_id == patient.id,
            Document.data_class == patient.data_class,
            SourceFile.status == "active",
            SourceFile.patient_id == patient.id,
            SourceFile.data_class == patient.data_class,
            AssistantHint.fact_id.is_(None)
            | (Fact.is_current & (Fact.patient_id == patient.id) & (Fact.data_class == patient.data_class)),
        )
        .options(selectinload(Document.fragments))
        .order_by(AssistantHint.created_at.desc(), AssistantHint.id)
    )


def _visible_hints(db: Session, patient: Patient):
    rows = db.execute(_query(patient)).all()
    if not rows:
        return
    existing = latest_facts(db, patient)
    with active_catalog(db):
        catalog = terms()
    seen = set()
    for hint, doc in rows:
        item, state, matches, action, revision = resolution.resolve(hint, doc, catalog, existing)
        if not state and len(matches) == 1 and resolution.covered(doc, item, matches[0]):
            continue
        sources = evidence(doc, item)
        if not sources:
            continue
        identity = digest(
            doc.id, item, state, hint.proposal["label"], action, sorted(str(f.id) for f in matches)
        )
        if identity in seen:
            continue
        seen.add(identity)
        yield hint, doc, item, state, matches, action, revision, sources


def pending_count(db: Session, patient: Patient) -> int:
    return sum(1 for _ in _visible_hints(db, patient))


def pending(db: Session, patient: Patient) -> dict:
    hints = []
    for hint, doc, item, state, matches, action, revision, sources in _visible_hints(db, patient):
        start, end = item["start"], item["end"]
        before, after = _context(doc.text, start, end)
        if prior := item.get("_subject_evidence"):
            before = doc.text[min(start, prior["start"]) : start]
        hints.append(
            {
                "id": str(hint.id),
                "doc_id": str(doc.id),
                "fragment_id": str(sources[0].fragment_id),
                "title": doc.title,
                "start": start,
                "end": end,
                "before": before,
                "after": after,
                "quote": doc.text[start:end],
                "kind": "context" if resolution.unclear(item) else "revision" if matches else "proposal",
                "proposal": resolution.clinical_fields(item),
                "fact_id": str(matches[0].id) if len(matches) == 1 else None,
                "related_ids": [str(f.id) for f in matches],
                "can_add": action == "add",
                "action": action,
                "revision": revision,
                "catalog_changed": bool(state),
                "catalog_state": state,
                "original_label": hint.proposal["label"],
            }
        )
    return {"pending": len(hints), "hints": hints}


def decide(db: Session, patient: Patient, hint_id: uuid.UUID, decision: str, revision: str | None = None) -> dict:
    lock_patient(db, patient.id)
    restoring = decision == "restore"
    row = db.execute(_query(patient, restoring=restoring).where(AssistantHint.id == hint_id)).one_or_none()
    if not row:
        raise Changed()
    hint, doc = row
    if restoring and hint.reviewer != db.info["actor"]:
        raise Changed()
    if not restoring and (decision != "dismiss" or revision is not None):
        previous = latest_facts(db, patient)
        with active_catalog(db):
            item, state, matches, action, current = resolution.resolve(hint, doc, terms(), previous)
        if (revision is not None and revision != current) or (decision != "add" and not revision):
            raise Changed()
        if decision == "other":
            if not resolution.unclear(item):
                raise Changed()
        elif decision != "dismiss" and (decision != action or matches or (state and not revision)):
            raise Changed()
    hint.decision = None if restoring else decision
    hint.reviewer = None if restoring else db.info["actor"]
    now = datetime.now(UTC)
    hint.reviewed_at = None if restoring else now
    run = IngestionRun(
        patient_id=patient.id,
        kind="hint_review",
        agent=db.info["actor"],
        status="done",
        finished_at=now,
        report={"decision": decision},
    )
    db.add(run)
    db.flush()
    if decision in {"dismiss", "other", "restore"}:
        return {"fact_id": None}
    sources = evidence(doc, item)
    if prior := item.get("_subject_evidence"):
        sources.extend(evidence(doc, prior))
    if not sources:
        raise Changed()
    value = resolution.clinical_fields(item)
    value.update(
        source_method="model",
        review_reason="meaning",
        subject="patient",
        requested_review=True,
        known_at=doc.doc_date.isoformat() if doc.doc_date else None,
    )
    value.setdefault("negated", False)
    if decision == "patient":
        value["subject_position"] = item["start"]
        value["review_reason"] = "subject"
        value["model_subject"] = item.get("subject", "unclear")
        value.pop("alias_candidate", None)
    if state in ("removed", "conflict", "unit"):
        value["quality_issue"] = "meaning"
        if state in ("removed", "conflict") and (literal := value.pop("term_candidate", None)):
            # Утраченную привязку нельзя восстановить по одному совпадению названия.
            value["term_literal"] = literal
    key = fact_key(value, doc.logical_key)
    if previous.get(key) and previous[key].is_current:
        raise Changed()
    fact = save_version(db, run, key, patient.data_class, value, sources, previous.get(key))
    db.flush()
    return {"fact_id": str(fact.id)}
