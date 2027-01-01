"""Сопоставление подсказки с источником, действующим словарём и версиями фактов."""

from sqlalchemy import select
from sqlalchemy.orm import object_session

from ..extraction.catalog import term_key
from ..extraction.language import CLINICAL_TYPES
from ..extraction.subject_context import (
    patient_subject_supported,
    recipient_statement,
    stale_subject_evidence,
)
from ..extraction.term_matching import _fold
from ..facts.evidence import fact_key
from ..facts.schema import corrected_value
from ..models import Document, Fact
from . import term_hints
from .plans import digest


def unclear(item):
    return item.get("review_reason") == "subject" or item.get("subject", "patient") != "patient"


def clinical_fields(item):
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


def identity(kind, fact_id, payload):
    if kind == "term":
        # У другого совпадения в том же документе не должно быть второй
        # карточки или повторного запроса после решения о снятии.
        return digest(kind, *term_hints.key(payload))
    # Версия всего словаря не входит в идентичность клинического предложения.
    return digest(kind, fact_id, {k: v for k, v in payload.items() if k not in {"_catalog", "_not_repeated"}})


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


def subject_view(doc, proposal):
    """Сохранить мнение модели отдельно от клинической принадлежности и решения врача."""
    item = proposal.copy()
    if not unclear(item):
        return item
    opinion = item.get("model_subject")
    if item.get("author") == "informant" and recipient_statement(doc, item):
        # Утверждение уже есть в клиническом тексте. Авторство сверит врач
        # на той же карточке, вместо второй задачи о принадлежности.
        item.update(author="clinician", subject="patient", review_reason="meaning", quality_issue="author")
        return item
    if (
        doc.doc_type in CLINICAL_TYPES and opinion in {None, "patient"}
        and stale_subject_evidence(doc.text, item["start"], item["end"], item)
    ):
        item.update(subject="patient", review_reason="meaning")
        item.pop("_subject_evidence", None)
    elif opinion == "patient" and patient_subject_supported(doc, item):
        item.update(subject="patient", review_reason="meaning")
    else:
        if item.get("subject") != "other":
            item["subject"] = "unclear"
        item["review_reason"] = "subject"
    return item


def subject_identity(proposal):
    # Новая оценка того же субъекта не должна отменять явное решение врача.
    fields = {k: v for k, v in proposal.items() if k not in {"subject", "model_subject", "review_reason"}}
    if fields.get("quality_issue") == "subject":
        fields.pop("quality_issue")
    if "other" in (proposal.get("subject"), proposal.get("model_subject")):
        fields["subject"] = "other"
    return identity("context", None, fields)


def resolve(hint, doc, catalog, previous):
    item = subject_view(doc, hint.proposal)
    state, term = catalog_state(item, catalog)
    if hint.kind == "term":
        if state == "alias":
            item["alias_candidate"] = {**item["alias_candidate"], "label": term.label}
        elif state in {"removed", "conflict"}:
            item.pop("alias_candidate", None)
        return item, state, [], None, digest(hint.id, doc.id, doc.version, item, state)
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
        action = "patient" if unclear(item) else "manual" if state else "add"
    revision = digest(hint.id, doc.id, doc.version, clinical_fields(item), action, state, sorted(str(f.id) for f in matches))
    if item.get("_not_repeated"):
        revision = digest(revision, "not_repeated")
    return item, state, matches, action, revision


def _reviewed_proposal(item: dict, fact: Fact) -> dict:
    """Сравниваем с решением врача, сохраняя новые расхождения и предупреждения."""
    if item.get("review_advice"):
        if fact.confirmation_status == "rejected":
            return {**item, "review_advice": None, "model_suggestion": None, "quality_issue": None}
        return item
    change = item.get("model_suggestion")
    if not change or fact.confirmation_status != "corrected":
        return item
    if any(fact.value.get(key) != value for key, value in change.items()):
        return item
    try:
        proposed = corrected_value(item, change)
    except ValueError:
        return item
    proposed.pop("model_suggestion", None)
    addressed = {
        "action": {"action", "intent"}, "author": {"author"}, "date": {"date"},
        "dose": {"dose", "frequency"}, "denial": {"negated"}, "meaning": {"label", "uncertain"},
        "incomplete": {"label", "dose", "frequency", "reason"},
    }
    if addressed.get(proposed.get("quality_issue"), set()).intersection(change):
        proposed.pop("quality_issue")
    return proposed


def new_information(item: dict, fact: Fact) -> bool:
    item = _reviewed_proposal(item, fact)
    if (item["fact_type"], item.get("code")) != (fact.fact_type, fact.code):
        return True
    if fact.value.get("subject", "patient") != item.get("subject", "unclear" if unclear(item) else "patient"):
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
            "intake_period",
            "dose",
            "date",
            "frequency",
            "amount",
            "unit",
            "reason",
            "alias_candidate",
            "author",
            "quality_issue",
            "review_advice",
            "model_suggestion",
            "strength",
            "duration_text",
            "prior_dose",
            "end_date",
            "comparator",
            "qualitative",
        )
    )


def covered(doc: Document, item: dict, fact: Fact) -> bool:
    """Полный разбор мог сохранить утверждение после постановки подсказки в очередь."""
    item = _reviewed_proposal(item, fact)
    if new_information(item, fact) or term_key(item["label"]) != term_key(fact.value["label"]):
        return False
    if unclear(item) != unclear(fact.value):
        return False
    if any(
        item.get(field) is not None and item[field] != fact.value.get(field)
        for field in ("term_position", "term_candidate", "term_literal", "date_approximate", "duration_days", "duration_text")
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
