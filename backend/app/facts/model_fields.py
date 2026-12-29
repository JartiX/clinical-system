"""Разрешённые поля факта для сопоставления и подбора оснований без текста карты."""

import re

from sqlalchemy.orm import object_session

from ..extraction.measurements import reference_status
from ..extraction.rules import _code_term
from ..ingest.questionnaires import can_confirm
from ..instruments import scoring_key, standard_maxima
from ..models import Fact


def exact_day(fact: Fact):
    if fact.occurred_precision == "day" and not fact.value.get("date_approximate"):
        return fact.occurred_start
    return None


def checked_measurement(fact: Fact, term) -> dict:
    value = fact.value
    if "instrument" in value:
        instrument, _ = scoring_key(value, object_session(fact))
        if (
            fact.confirmation_status != "confirmed"
            or not instrument
            or not instrument.loinc_total
            or instrument.loinc_total != term.code
            or not can_confirm(value, object_session(fact))
            or value.get("stated_total") not in (None, value["total"])
        ):
            raise ValueError("Для предложения нужна полная проверенная анкета с согласованной суммой")
        amount = value["total"]
        unit = term.unit
    else:
        amount = value.get("amount")
        unit = value.get("unit")
    invalid = ValueError("Проверьте значение и единицу измерения перед запросом")
    if (
        fact.negated
        or value.get("missing")
        or type(amount) not in (int, float)
        or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,4})?", str(amount))
        or not isinstance(unit, str)
        or not (unit == term.unit or (term.unit_pattern and term.unit_pattern.fullmatch(unit.casefold())))
        or len(unit) > 24
    ):
        raise invalid
    comparator = value.get("comparator")
    maxima = standard_maxima(object_session(fact))
    if term.code in maxima and (
        comparator or amount % 1 or maxima[term.code] is None or amount > maxima[term.code]
    ):
        raise invalid
    result = {"amount": amount, "unit": unit}
    if value.get("derived"):
        result["derived"] = True
    if value.get("unit_inferred"):
        result["unit_inferred"] = True
    if value.get("reference_status") and reference_status(value) != "unknown":
        result["reference_status"] = reference_status(value)
    if comparator is not None:
        if comparator not in (">", "<", "≥", "≤"):
            raise invalid
        result["comparator"] = comparator
    return result


def safe_fact(fact: Fact, first) -> dict:
    # Не берём даже подпись из карты: после коррекции в ней возможен любой текст.
    term = _code_term(fact.fact_type, fact.code)
    if not term or not term.code:
        raise ValueError("Для предложений выберите факты с кодами из клинического справочника")
    item = {
        "type": term.fact_type,
        "code": term.code,
        "term": term.label,
        "negated": fact.negated,
        "uncertain": bool(fact.value.get("uncertain")),
        "missing": bool(fact.value.get("missing")),
    }
    if fact.fact_type == "measurement" and not (term.calculation == "ecg" and fact.value.get("qualitative")):
        item.update(checked_measurement(fact, term))
    if fact.fact_type == "medication":
        dose = fact.value.get("dose")
        if isinstance(dose, str) and re.fullmatch(
            r"[0-9]{1,5}(?:[.,][0-9]{1,4})? (?:мг|мкг|г|мл|таб[.]|капс[.])(?:/сут)?", dose
        ):
            item["dose"] = dose
    if when := exact_day(fact):
        item["day"] = (when - first).days
    for field, permitted in (
        ("author", ("clinician", "patient", "informant", "unknown")),
        ("intent", ("prescription", "actual", "mention")),
        ("action", ("start", "change", "stop", "taking", "prescribed", "mention", "not_taking")),
    ):
        if fact.value.get(field) in permitted:
            item[field] = fact.value[field]
    return item


def fact_records(facts: dict[str, Fact]) -> dict[str, dict]:
    """Дни отсчитываются от первой точной даты только среди выбранных врачом фактов."""
    first = min((day for fact in facts.values() if (day := exact_day(fact))), default=None)
    return {key: safe_fact(fact, first) for key, fact in facts.items()}
