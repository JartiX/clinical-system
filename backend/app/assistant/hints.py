"""Временные подсказки привязаны к версии источника и к решению врача, если оно уже есть."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session, selectinload

from ..extraction.catalog import active_catalog, term_key, terms
from ..extraction.model_context import stale_subject_evidence
from ..extraction.rules import _CLINICAL_TYPES, _fold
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
            and (bool(code) or term_key(label) == term_key(item["label"]))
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


def _matches(doc: Document, item: dict, existing):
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
                return [fact]
            if _same_concept(item, fact):
                matches.append(fact)
    return matches


def related(doc: Document, item: dict, existing):
    matches = _matches(doc, item, existing)
    return matches[0] if len(matches) == 1 else None


def _identity(kind, fact_id, payload):
    # Версия всего словаря не входит в идентичность клинического предложения.
    return digest(kind, fact_id, {k: v for k, v in payload.items() if k != "_catalog"})


def catalog_state(value, catalog):
    """Проверяем только привязку названия, кода, единицы и предлагаемого синонима."""
    kind, code = value["fact_type"], value.get("code")
    literal = value.get("term_candidate") or value.get("term_literal") or value["label"]
    label = term_key(literal)
    matches = [
        term for term in catalog if term.fact_type == kind
        and (term_key(term.label) == label or term.pattern.fullmatch(_fold(literal)))
    ]
    alias = value.get("alias_candidate")
    linked_code = code or (alias and alias.get("code"))
    target = next((t for t in catalog if t.fact_type == kind and t.code == linked_code), None) if linked_code else None
    if linked_code and not target:
        return "removed", None
    if len(matches) > 1 or (target and matches and target not in matches):
        return "conflict", None
    term = matches[0] if matches else target
    if term and kind == "measurement" and value.get("unit"):
        unit = value["unit"]
        if term.unit != unit and not (term.unit_pattern and term.unit_pattern.fullmatch(_fold(unit))):
            return "unit", None
    if code and target and term_key(target.label) != term_key(value["label"]):
        return "renamed", target
    if not code and matches:
        return "recognized", term
    if alias and target and term_key(alias["label"]) != term_key(target.label):
        return "alias", target
    return None, term


def _resolve(hint, doc, catalog, previous):
    item = hint.proposal.copy()
    start, end = item["start"], item["end"]
    if doc.doc_type in _CLINICAL_TYPES and stale_subject_evidence(doc.text, start, end, item):
        item.update(subject="patient", review_reason="meaning")
        item.pop("_subject_evidence", None)
    state, term = catalog_state(item, catalog)
    if state == "alias":
        item["alias_candidate"] = {**item["alias_candidate"], "label": term.label}
    elif state in ("recognized", "renamed"):
        item.update(code=term.code, label=term.label, dictionary_match=True)
        item.pop("alias_candidate", None)
        if literal := item.pop("term_candidate", None):
            item["term_literal"] = literal
    elif state:
        # Устаревший код нельзя переносить в карту даже при ручной сверке.
        item.pop("alias_candidate", None)
        item.update(code=None, review_reason=item.get("review_reason") or "meaning")
    if _unclear(item):
        if item.get("subject") != "other":
            item["subject"] = "unclear"
        item["review_reason"] = "subject"
    matches = _matches(doc, item, previous)
    if item.get("code") != hint.proposal.get("code"):
        matches.extend(f for f in _matches(doc, hint.proposal, previous) if f not in matches)
    prior = previous.get(fact_key(item, doc.logical_key))
    if prior and prior.is_current and prior not in matches:
        matches.append(prior)
    if hint.fact_id and all(f.id != hint.fact_id for f in matches):
        matches.extend(f for f in previous.values() if f.is_current and f.id == hint.fact_id)
    action = None
    if not matches and not hint.fact_id and item["fact_type"] != "diagnosis":
        action = "patient" if _unclear(item) else "manual" if state else "add"
    revision = digest(hint.id, doc.id, doc.version, _clinical_fields(item), action, state, sorted(str(f.id) for f in matches))
    return item, state, matches, action, revision


def _new_information(item: dict, fact: Fact) -> bool:
    if (item["fact_type"], item.get("code")) != (fact.fact_type, fact.code):
        return True
    if fact.value.get("subject", "patient") != item.get("subject", "unclear" if _unclear(item) else "patient"):
        return True
    if item.get("negation_scope") in {"other", "frequency", "unclear"} and (
        item["negation_scope"] != fact.value.get("negation_scope")
    ):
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
            "quality_issue",
            "strength",
            "prior_dose",
            "end_date",
            "comparator",
            "qualitative",
        )
    )


def collect(
    db: Session, doc: Document, items: list[dict], existing, *, focused: bool,
    mergeable: list[tuple[dict, bool]] | None = None,
) -> list[str]:
    """При полном разборе сюда попадают только конфликт с решением или отдельное спорное место."""
    if not items:
        return []
    result = []
    seen = {
        _identity(h.kind, h.fact_id, h.proposal): h
        for h in db.scalars(select(AssistantHint).where(AssistantHint.document_id == doc.id))
    }
    # Решение о принадлежности относится к той же фразе и тому же утверждению.
    # После подтверждения факта меняется его версия, но не предмет этого решения.
    subjects = {
        _identity("context", None, hint.proposal): hint.decision
        for hint in seen.values() if hint.decision in {"patient", "other"}
    }
    for item in items:
        if not evidence(doc, item):
            continue
        payload = _clinical_fields(item)
        payload.update(start=item["start"], end=item["end"])
        if context := item.get("_subject_evidence"):
            payload["_subject_evidence"] = {"start": context["start"], "end": context["end"]}
        subject = subjects.get(_identity("context", None, payload)) if subjects else None
        if subject == "other":
            continue
        if mergeable is not None:
            mergeable.append((item, subject == "patient"))
        if subject == "patient":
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
        fingerprint = _identity(kind, fact.id if fact else None, payload)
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
        if not _new_information(proposal, current):
            continue
        fragments = {part.id for part in doc.fragments}
        if any(s.fragment_id in fragments and s.quote_start < proposal["end"] and s.quote_end > proposal["start"]
               for s in current.sources):
            hint.fact_id = current.id
            hint.digest = _identity(hint.kind, current.id, proposal)


def move_hints(db: Session, original, current, fact_ids):
    """Правка специальности не меняет текст, координаты и решения по подсказкам."""
    for hint in db.scalars(select(AssistantHint).where(AssistantHint.document_id == original)):
        if hint.fact_id and hint.fact_id not in fact_ids:
            continue
        hint.document_id = current
        if hint.fact_id:
            hint.fact_id = fact_ids[hint.fact_id]
            hint.digest = _identity(hint.kind, hint.fact_id, hint.proposal)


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


def _covered(doc: Document, item: dict, fact: Fact) -> bool:
    """Полный разбор мог сохранить утверждение после постановки подсказки в очередь."""
    if _new_information(item, fact) or term_key(item["label"]) != term_key(fact.value["label"]):
        return False
    if _unclear(item) != _unclear(fact.value):
        return False
    if any(
        item.get(field) is not None and item[field] != fact.value.get(field)
        for field in ("term_position", "term_candidate", "term_literal", "date_approximate", "duration_days")
    ):
        return False
    # Совпадения ключа или пересечения цитат недостаточно: возможна другая
    # реплика о том же событии либо новая подсказка о принадлежности.
    fragments = {part.id for part in doc.fragments}
    spans = {(s.quote_start, s.quote_end) for s in fact.sources if s.fragment_id in fragments}
    return all(
        (span["start"], span["end"]) in spans
        for span in (item, item.get("_subject_evidence")) if span
    )


def _visible_hints(db: Session, patient: Patient):
    rows = db.execute(_query(patient)).all()
    if not rows:
        return
    existing = latest_facts(db, patient)
    with active_catalog(db):
        catalog = terms()
    for hint, doc in rows:
        item, state, matches, action, revision = _resolve(hint, doc, catalog, existing)
        if not state and len(matches) == 1 and _covered(doc, item, matches[0]):
            continue
        sources = evidence(doc, item)
        if not sources:
            continue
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
                "kind": "context" if _unclear(item) else "revision" if matches else "proposal",
                "proposal": _clinical_fields(item),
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
            item, state, matches, action, current = _resolve(hint, doc, terms(), previous)
        if (revision is not None and revision != current) or (decision != "add" and not revision):
            raise Changed()
        if decision == "other":
            if not _unclear(item):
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
    value = _clinical_fields(item)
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
