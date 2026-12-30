"""Извлечение значений показателей и расчёты по согласованным измерениям."""

import re
from collections import defaultdict
from functools import lru_cache

from .catalog import Term
from .catalog import terms as _terms
from .dates import NUMBER, TimeMention, parse_number
from .measurements import bazett_results, normalized_unit, observation
from .term_matching import Match, _matches

_VALUE = re.compile(
    rf"[\s:=(—–-]*(?:(?:состав(?:ил\w*|ляет)|повышен\w*|понижен\w*)\s+(?:до\s+)?)?"
    rf"(?P<cmp>[<>≤≥])?\s*(?P<value>{NUMBER})(?![\w])"
)
_MEASUREMENT_MISSING = re.compile(
    r"\bне\s+(?:измер\w*|сдава\w*|определ\w*|провод\w*)|нет\s+(?:данных|результат\w*)\b"
)


def _continued_unit(clause: str, following: str) -> int:
    """Единица из следующей строки относится к незавершённому численному результату."""
    if not clause or not clause[-1].isdigit() or not following.strip():
        return 0
    hits = _matches(clause)
    if not hits or not hits[-1].term.unit_pattern or hits[-1].term.calculation != "lab":
        return 0
    match = hits[-1].term.unit_pattern.match(following)
    if not match or not re.match(r"[ \t]*(?:[.,;|)]|$)", following[match.end():].rstrip("\r\n")):
        return 0
    return match.end()


def _measurement_fields(
    clause: str, hit: Match, negated: bool, times: list[TimeMention], right: int
) -> dict | None:
    term = hit.term
    # В «анализ от 12.03.2025 — 6 мг/л» число дня не является результатом.
    offset = hit.end
    for when in times:
        if when.start >= offset and re.fullmatch(r"[\s:]*((?:от|за|на)\s*)?", clause[offset : when.start]):
            offset = when.end
            break
    text = clause[offset:right]
    if term.calculation in {"lab", "qt", "qtc", "heart_rate", "pulse", "systolic", "diastolic", "ecg"}:
        if term.calculation != "ecg" and (negated or _MEASUREMENT_MISSING.match(text.lstrip(" :—-"))):
            return {"negated": True, "missing": True} if term.calculation == "lab" else None
        if term.calculation == "heart_rate":
            text = text.removeprefix(".")
        return observation(hit, clause, text)
    value = _VALUE.match(text)
    if not value:
        if negated or _MEASUREMENT_MISSING.match(text.lstrip(" :—-")):
            return {"negated": True, "missing": True}
        return None
    position = offset + value.start("value")
    if re.match(r"\s+\d|[.,]?■", text[value.end():]):
        # Результат с разрывом посередине нельзя использовать и для расчёта ИМТ.
        return None
    if any(time.start <= position < time.end for time in times):
        return None
    amount = parse_number(value["value"])
    unit_match = term.unit_pattern.match(text, value.end()) if term.unit_pattern else None
    tail = text[unit_match.end() if unit_match else value.end() :]
    if re.match(r"\s*(?:/|[-–—]\s*\d|[.,]\d)", tail):
        return None
    # Не подставлять единицу по умолчанию вместо явно указанной неизвестной.
    if not unit_match and re.match(
        r"\s*(?!(?:и|при|от|на|в|за|с|по|был\w*|рост|вес|имт)\b)[а-яa-z%µμ]", tail
    ):
        return None
    unit = None if term.unit_requires_match else term.unit
    if unit_match:
        unit = normalized_unit(unit_match[0])
        if unit.startswith(("балл", "из")) or term.calculation == "bmi":
            unit = term.unit
    if term.calculation == "height" and unit_match is None and 1 <= amount <= 3:
        unit = "м"
    return {"amount": amount, "unit": unit, **({"comparator": value["cmp"]} if value["cmp"] else {})}


def _bmi_values(entries: list[dict], calculations: dict[str, Term]) -> dict | None:
    values = {}
    for fact in entries:
        kind = calculations[fact["code"]].calculation
        if (kind == "height" and fact.get("unit") not in {"м", "см"}) or (
            kind == "weight" and fact.get("unit") not in {"кг", "г"}
        ):
            return None
        factor = {"см": 0.01, "г": 0.001}.get(fact.get("unit"), 1)
        value = fact["amount"] * factor
        if kind in values and values[kind] != value:
            return None
        values[kind] = value
    height, weight = values.get("height", 0), values.get("weight", 0)
    if not (0.5 <= height <= 3 and 10 <= weight <= 700):
        return None
    return {"amount": round(weight / height**2, 1)}


def derive_bmi(facts: list[dict]) -> list[dict]:
    """Рассчитать ИМТ из измерений одного документа и сохранить обе цитаты."""
    calculations = {term.code: term for term in _terms() if term.calculation in {"height", "weight", "bmi"}}
    bmi = next(term for term in calculations.values() if term.calculation == "bmi")
    measurements = defaultdict(list)
    existing = {
        fact.get("date")
        for fact in facts
        if fact.get("code") == bmi.code and "amount" in fact and not fact.get("negated")
    }
    for fact in facts:
        if (
            fact.get("code") not in calculations
            or fact.get("date") in existing
            or fact.get("precision") not in {"day", "unknown"}
            or fact.get("negated")
            or fact.get("uncertain")
            or fact.get("review_reason")
            or fact.get("subject", "patient") != "patient"
            or fact.get("comparator")
            or "amount" not in fact
        ):
            continue
        measurements[(fact.get("date"), fact.get("author"))].append(fact)
    derived = []
    for (measured_on, _), entries in measurements.items():
        if not measured_on and len({fact.get("fragment_id") for fact in entries}) > 1:
            continue
        value = _bmi_values(entries, calculations)
        if value is None:
            continue
        evidence = [
            {key: item[key] for key in ("fragment_id", "start", "end") if key in item} for item in entries
        ]
        unique = [dict(items) for items in dict.fromkeys(tuple(item.items()) for item in evidence)]
        first = entries[0]
        last_end = (
            max(item["end"] for item in unique)
            if len({item.get("fragment_id") for item in unique}) == 1
            else first["end"]
        )
        derived.append(
            {
                **{
                    key: first[key]
                    for key in ("fragment_id", "date", "precision", "date_origin", "author", "start")
                    if key in first
                },
                "end": last_end,
                "fact_type": "measurement",
                "code": bmi.code,
                "label": bmi.label,
                "unit": bmi.unit,
                "negated": False,
                "uncertain": False,
                "derived": True,
                "evidence": unique,
                **value,
            }
        )
    return derived


@lru_cache
def observation_codes() -> frozenset[str]:
    # У прежних лабораторных показателей с заданной единицей уже есть ключи и решения врача.
    return frozenset(
        t.code
        for t in _terms()
        if t.code
        and (
            t.calculation
            in {
                "heart_rate",
                "pulse",
                "systolic",
                "diastolic",
                "qt",
                "qtc",
                "ecg",
                "bazett",
            }
            or (t.calculation == "lab" and not t.unit)
        )
    )


def derive_qtc(facts: list[dict]) -> list[dict]:
    """Рассчитать QTc по Базетту независимо от указанного в заключении QTc."""
    return bazett_results(facts, {term.calculation: term for term in _terms() if term.calculation})
