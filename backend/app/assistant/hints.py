"""Временные подсказки привязаны к версии источника и к решению врача, если оно уже есть."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session, selectinload

from ..extraction.catalog import active_catalog, catalog_revision
from ..facts.repository import (
    _context,
    evidence,
    fact_key,
    latest_facts,
    lock_patient,
    save_version,
)
from ..models import AssistantHint, Document, Fact, IngestionRun, Patient, SourceFile
from .plans import Changed, digest


def _unclear(item):
    return item.get("review_reason") == "subject" or item.get("subject", "patient") != "patient"


def _clinical_fields(item):
    return {k: v for k, v in item.items() if not k.startswith("_") and k not in {"start", "end", "evidence"}}


def _same_concept(item: dict, fact: Fact) -> bool:
    def matches(kind, code, label):
        return (
            kind == item["fact_type"]
            and code == item.get("code")
            and (bool(code) or label.casefold() == item["label"].casefold())
        )

    if matches(fact.fact_type, fact.code, fact.value["label"]):
        return True
    if fact.version < 2:
        return False
    # Врач мог исправить сам тип или код. Не открываем повторно исходное утверждение
    # под другим ключом из-за расхождения в отрицании, дозе или дате.
    db = object_session(fact)
    if db is None:
        return False
    previous = db.execute(
        select(Fact.fact_type, Fact.code, Fact.value["label"].astext).where(
            Fact.patient_id == fact.patient_id,
            Fact.logical_key == fact.logical_key,
            Fact.version < fact.version,
        )
    )
    return any(matches(kind, code, label) for kind, code, label in previous if label)


def related(doc: Document, item: dict, existing):
    key = fact_key(item, doc.logical_key)
    matches = []
    fragments = {part.id for part in doc.fragments}
    for fact in existing.values():
        if not fact.is_current:
            continue
        if any(
            s.fragment_id in fragments and s.quote_start < item["end"] and s.quote_end > item["start"]
            for s in fact.sources
        ):
            if key == fact.logical_key:
                return fact
            if _same_concept(item, fact):
                matches.append(fact)
    return matches[0] if len(matches) == 1 else None


def _new_information(item: dict, fact: Fact) -> bool:
    if (item["fact_type"], item.get("code")) != (fact.fact_type, fact.code):
        return True
    if _unclear(item) and fact.value.get("subject", "patient") != item.get("subject", "unclear"):
        return True
    return any(
        item.get(k) is not None
        and item[k] != fact.value.get(k, False if k in {"negated", "uncertain"} else None)
        for k in (
            "negated",
            "uncertain",
            "action",
            "intent",
            "dose",
            "date",
            "frequency",
            "amount",
            "unit",
            "reason",
            "alias_candidate",
            "author",
        )
    )


def collect(db: Session, doc: Document, items: list[dict], existing, *, focused: bool) -> list[str]:
    """При полном разборе сюда попадают только конфликт с решением или отдельное спорное место."""
    if not items:
        return []
    result = []
    seen = {h.digest: h for h in db.scalars(select(AssistantHint).where(AssistantHint.document_id == doc.id))}
    revision = catalog_revision()
    for item in items:
        if not evidence(doc, item):
            continue
        fact = related(doc, item, existing)
        if fact:
            if not _new_information(item, fact):
                continue
            if not focused and fact.confirmation_status == "unconfirmed":
                continue
        elif not focused and not _unclear(item):
            continue
        if item["fact_type"] == "diagnosis" and not fact:
            continue
        if _unclear(item):
            kind = "context"
        else:
            kind = "revision" if fact else "proposal"
        payload = _clinical_fields(item)
        payload.update(start=item["start"], end=item["end"])
        if context := item.get("_subject_evidence"):
            payload["_subject_evidence"] = {"start": context["start"], "end": context["end"]}
        if item.get("code") or item.get("term_candidate"):
            payload["_catalog"] = revision
        fingerprint = digest(kind, fact.id if fact else None, payload)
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


def move_hints(db: Session, original, current, fact_ids):
    """Правка специальности не меняет текст, координаты и решения по подсказкам."""
    for hint in db.scalars(select(AssistantHint).where(AssistantHint.document_id == original)):
        if hint.fact_id and hint.fact_id not in fact_ids:
            continue
        hint.document_id = current
        if hint.fact_id:
            hint.fact_id = fact_ids[hint.fact_id]
            hint.digest = digest(hint.kind, hint.fact_id, hint.proposal)


def _query(patient: Patient):
    return (
        select(AssistantHint, Document)
        .join(Document, Document.id == AssistantHint.document_id)
        .join(SourceFile, SourceFile.id == Document.source_file_id)
        .outerjoin(Fact, Fact.id == AssistantHint.fact_id)
        .where(
            AssistantHint.decision.is_(None),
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


def pending_count(db: Session, patient: Patient) -> int:
    return db.scalar(_query(patient).with_only_columns(func.count(AssistantHint.id)).order_by(None))


def _can_add(hint, doc, previous, revision):
    value = hint.proposal
    if hint.kind != "proposal" or hint.fact_id or _unclear(value) or value["fact_type"] == "diagnosis":
        return False
    if value.get("_catalog", revision) != revision or related(doc, value, previous):
        return False
    prior = previous.get(fact_key(value, doc.logical_key))
    return not prior or not prior.is_current


def pending(db: Session, patient: Patient) -> dict:
    hints = []
    rows = db.execute(_query(patient)).all()
    if not rows:
        return {"pending": 0, "hints": []}
    existing = latest_facts(db, patient)
    with active_catalog(db):
        revision = catalog_revision()
    for hint, doc in rows:
        item = hint.proposal
        sources = evidence(doc, item)
        if not sources:
            continue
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
                "kind": hint.kind,
                "proposal": _clinical_fields(item),
                "fact_id": str(hint.fact_id) if hint.fact_id else None,
                "can_add": _can_add(hint, doc, existing, revision),
                "catalog_changed": item.get("_catalog", revision) != revision,
            }
        )
    return {"pending": len(hints), "hints": hints}


def decide(db: Session, patient: Patient, hint_id: uuid.UUID, decision: str) -> dict:
    lock_patient(db, patient.id)
    row = db.execute(_query(patient).where(AssistantHint.id == hint_id)).one_or_none()
    if not row:
        raise Changed()
    hint, doc = row
    hint.decision = decision
    hint.reviewer = db.info["actor"]
    hint.reviewed_at = datetime.now(UTC)
    run = IngestionRun(
        patient_id=patient.id,
        kind="hint_review",
        agent=hint.reviewer,
        status="done",
        finished_at=hint.reviewed_at,
        report={"decision": decision},
    )
    db.add(run)
    db.flush()
    if decision == "dismiss":
        return {"fact_id": None}
    previous = latest_facts(db, patient)
    with active_catalog(db):
        if not _can_add(hint, doc, previous, catalog_revision()):
            raise Changed()
    item = hint.proposal
    sources = evidence(doc, item)
    if not sources:
        raise Changed()
    value = _clinical_fields(item)
    value.update(
        source_method="model",
        review_reason="meaning",
        requested_review=True,
        known_at=doc.doc_date.isoformat() if doc.doc_date else None,
    )
    value.setdefault("negated", False)
    key = fact_key(value, doc.logical_key)
    fact = save_version(db, run, key, patient.data_class, value, sources, previous.get(key))
    db.flush()
    return {"fact_id": str(fact.id)}
