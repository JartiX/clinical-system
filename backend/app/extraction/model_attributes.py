"""Проверка свойств факта по одной цитате и согласование с локальным извлечением."""

import re

from ..facts.schema import Fields
from .attribute_alignment import exact_measurement, matched_measurement
from .dates import find_time_mentions
from .dosage import _DOSE_RE
from .language import temporal_boundary
from .model_concepts import Concept, resolve_concept
from .model_context import Assertion, quoted_frequency
from .model_medication import check_action, check_regimen, dosage_fields
from .term_matching import _fold


def _check_measurement(fields, terms, text, dates, context):
    if fields.amount is None:
        if not fields.negated or fields.unit is not None:
            raise ValueError()
        return
    if fields.negated or not exact_measurement(fields, terms, text, dates, context):
        raise ValueError()


def _check_properties(fields, text):
    kind = fields.fact_type
    if kind != "medication" and (fields.dose is not None or fields.action is not None):
        raise ValueError()
    if kind not in {"medication", "event"} and fields.intent is not None:
        raise ValueError()
    if kind != "measurement" and (fields.amount is not None or fields.unit is not None):
        raise ValueError()
    if fields.reason is not None and (
        not fields.reason or not re.search(r"(?<!\w)" + re.escape(_fold(fields.reason)) + r"(?!\w)", text)
    ):
        raise ValueError()


def _compatible(fields, text, concept, related, assertion, frequency, details, measured, scope):
    kind, terms = fields.fact_type, concept.terms
    if (
        concept.phrase is None
        and not assertion
        and terms
        and not related
        and (kind != "measurement" or fields.negated)
    ):
        raise ValueError()
    # Число может относиться к другому анализу, дате или предыдущей дозе.
    # Сопоставляем весь набор свойств с одним упоминанием, включая окружающее отрицание.
    compatible = [
        item
        for item in related
        if fields.negated == item.get("negated", False)
        and (fields.uncertain or not item.get("uncertain"))
        and (
            fields.dose is None
            or fields.dose == item.get("dose")
            or (
                not item.get("dose")
                and sum(t.term.fact_type == kind for t in terms) == 1
                and len(list(_DOSE_RE.finditer(text))) == 1
            )
        )
        and (frequency is None or not item.get("frequency") or details["frequency"] == item["frequency"])
        and (fields.amount is None or fields.amount == item.get("amount"))
        and (item is measured or fields.unit is None or fields.unit == item.get("unit"))
        and (
            fields.date is None
            or item.get("date_origin") != "text"
            or fields.date.isoformat() == item["date"]
        )
        and (item.get("action") in {None, "mention"} or fields.action == item["action"])
        and (item.get("intent") in {None, "mention"} or fields.intent == item["intent"]
             or kind == "event" and fields.intent is None)
        and not item.get("comparator")
    ]
    if related and not compatible:
        # Расхождение в смысле — повод показать две версии одной цитаты. Менять
        # назначение, диагноз, число или роль в таком предложении нельзя.
        if not (scope and len(related) == 1 and not assertion and not fields.uncertain):
            raise ValueError()
        local = related[0]
        if (
            fields.author != local["author"]
            or fields.negated == local.get("negated", False)
            or (fields.dose and fields.dose != local.get("dose"))
            or (fields.date and fields.date.isoformat() != local.get("date"))
            or any((fields.reason, frequency))
            or local.get("uncertain")
        ):
            raise ValueError()
        if kind == "medication":
            if {fields.action, local.get("action")} != {"taking", "not_taking"}:
                raise ValueError()
        elif kind not in {"symptom", "event"}:
            raise ValueError()
        details["_polarity_start"] = local["start"]

    return compatible


def _date_fields(result, fields, text, concept: Concept, dates, precision, assertion):
    terms, literal, code, kind = concept.terms, concept.literal, concept.code, fields.fact_type
    if fields.date:
        if len(dates) != 1 or dates[0].value != fields.date or dates[0].precision != precision:
            raise ValueError()
        if not assertion and any(
            temporal_boundary(text, term.start) > dates[0].start
            for term in terms if term is literal or (term.term.fact_type == kind and term.term.code == code)
        ):
            raise ValueError()
        result["date_origin"] = "text"
        if dates[0].approximate:
            result["date_approximate"] = True
    elif precision != "unknown":
        raise ValueError()


def _enrich(result, fields, compatible, assertion, action_evidence):
    kind = fields.fact_type
    if len(compatible) == 1:
        item = compatible[0]
        if (
            kind == "medication"
            and item.get("action") == "mention"
            and fields.action != "mention"
            and not assertion
            and not action_evidence
        ):
            raise ValueError()
        if any(result.get(key) and not item.get(key) for key in ("dose", "frequency", "reason", "date")):
            result["review_reason"] = "meaning"
            if fields.action == item.get("action") and fields.author == item.get("author"):
                result["_enrich_start"] = item["start"]
        if item.get("action") == "mention" and fields.action != "mention":
            result["review_reason"] = "meaning"
            if action_evidence and item["author"] == fields.author:
                result["_interpret_start"] = item["start"]


def validate_attributes(
    fields: Fields,
    quote: str,
    precision: str,
    anchor,
    context: list[dict],
    assertion: Assertion | None = None,
    frequency: str | None = None,
    novel: str | None = None,
    alias: str | None = None,
    scope: str | None = None,
    action_evidence: str | None = None,
    *,
    prescribed: bool = False,
) -> dict:
    """Проверить опорные значения и явные противоречия без требования распознать каждую фразу правилами."""
    kind = fields.fact_type
    text = _fold(quote)
    measured = (
        matched_measurement(fields, quote, context)
        if kind == "measurement" and not assertion and novel is None and alias is None
        else None
    )
    check_action(fields, quote, assertion, scope, action_evidence)
    concept = resolve_concept(fields, quote, assertion, novel, alias, scope, measured)
    code, label = concept.code, concept.label
    literal, terms = concept.literal, concept.terms
    if assertion:
        text = assertion.text
        context = [item for item in context if item["end"] > assertion.start]
    _check_properties(fields, text)
    related = [
        item for item in context if item["fact_type"] == kind and item.get("code") == code
        and (code or literal is None or _fold(item["label"]) == _fold(label))
    ]
    if kind == "medication":
        check_regimen(fields, text, related, terms, assertion, frequency, prescribed=prescribed)
    dates = find_time_mentions(
        text,
        anchor,
        prefer_future=fields.intent == "prescription",
        narrative_anchor=assertion.narrative_anchor if assertion else None,
    )
    details, shared_action = dosage_fields(fields, text, terms, literal, dates, assertion, prescribed=prescribed)
    if frequency is not None:
        if kind not in {"medication", "symptom", "event"}:
            raise ValueError()
        details["frequency"] = quoted_frequency(
            frequency, text, [literal] if shared_action else terms, scope, kind
        )
    if kind == "measurement" and not literal:
        fields.code = code
        if measured is None:
            _check_measurement(fields, terms, text, dates, context)
    compatible = _compatible(fields, text, concept, related, assertion, frequency, details, measured, scope)
    novel, alias_target = concept.phrase, concept.alias
    result = fields.model_dump(mode="json", exclude_none=True)
    result.update(details)
    if novel is not None:
        # Отрицательное высказывание служит якорем цитаты, предлагать его для словаря нельзя.
        result["term_candidate" if label == novel and not concept.incomplete else "term_literal"] = novel
        result["review_reason"] = "meaning"
        if concept.incomplete:
            result["quality_issue"] = "incomplete"
    if alias_target is not None:
        result["alias_candidate"] = alias_target
    if assertion:
        result["_assertion_start"] = assertion.start
    if not related or assertion:
        # Пересказ с точной цитатой всё ещё может ошибочно интерпретировать слова пациента.
        result["review_reason"] = "meaning"
    result.update(code=code, label=label, precision=precision)
    _date_fields(result, fields, text, concept, dates, precision, assertion)
    _enrich(result, fields, compatible, assertion, action_evidence)
    return result
