"""Извлечение значений показателей и расчёты по согласованным измерениям."""

import re
from collections import defaultdict
from functools import lru_cache

from .catalog import Term
from .catalog import terms as _terms
from .dates import TimeMention, parse_number
from .measurements import (
    _VALUE,
    NON_BLOOD_MATERIAL,
    _leading_unit,
    apply_comparison,
    bazett_results,
    incomplete_reading,
    invalid_observation,
    mark_specimen,
    normalized_unit,
    observation,
    specimen_name,
)
from .term_matching import Match, _matches

_NOT_PERFORMED = re.compile(
    r"\bне\s+(?:измер\w*|сдава\w*|определял\w*|проводил\w*|проведен\w*|"
    r"выполня\w*|исследовал\w*|выполнен\w*)\b"
)
_PENDING = re.compile(r"\b(?:ожида\w*|в\s+работе|не\s+(?:готов\w*|поступил\w*))\b")
_UNAVAILABLE = re.compile(r"\b(?:нет\s+(?:данных|результат\w*)|не\s+(?:получен\w*|указан\w*)|неизвестен)\b")
_RESULT_STATES = (("not_performed", _NOT_PERFORMED), ("pending", _PENDING), ("unavailable", _UNAVAILABLE))
_ABSENT = re.compile(
    r"(?:отсутству\w*|отрицательн\w*|не\s+(?:обнаруж\w*|выявл\w*|определя\w*))\b"
)
_INLINE_MATERIAL = re.compile(
    rf"^\s*\(?(?:в\s+)?(?P<specimen>{NON_BLOOD_MATERIAL})\b\s*\)?"
)
_LAB_STATUS_LABEL = re.compile(r"^(?:результат\w*\s*[:=]?\s*)")
_CLOSED_NEGATION = re.compile(r"\b(?:нет|не\s+(?:выявлен\w*|обнаружен\w*|выслушива\w*))\s*[,;]\s*$")
_ELAPSED = r"(?:через|спустя)\s+\d+(?:[.,]\d+)?\s*(?:мин\w*|час\w*|сут\w*|дн\w*|недел\w*)"
_RELATIVE_TIME = re.compile(
    r"\b(?:(?P<history>при\s+рождени\w*|в\s+(?:раннем\s+)?детств\w*|"
    r"в\s+возрасте\s+(?:\d+(?:[.,]\d+)?\s*)?(?:лет|год\w*|месяц\w*|недел\w*|дн\w*|сут\w*))|"
    rf"(?:{_ELAPSED}\s+)?"
    r"(?:до|после)\s+(?:прием\w*|введени\w*|нагрузк\w*|лечени\w*|"
    r"вмешательств\w*|операци\w*|обследовани\w*|процедур\w*)(?:\s+(?:лекарств\w*|препарат\w*|лс))?|"
    rf"{_ELAPSED}|в\s+покое|натощак|утром|вечером|днем|ночью)\b"
)


def missing_measurement(text: str) -> bool:
    """Непроведённое исследование и ожидаемый результат не равны отрицательному результату."""
    return any(pattern.search(text) for _, pattern in _RESULT_STATES)


def _missing_fields(text: str) -> dict | None:
    for status, pattern in _RESULT_STATES:
        if pattern.match(text):
            return {"negated": True, "missing": True, "result_status": status}
    return None


def reading_context(clause: str, hit: Match, limit: int) -> tuple[str | None, bool]:
    """Привязать относительное время к ближайшему замеру, не меняя дату источника."""
    previous_separator = max(clause.rfind(mark, 0, hit.start) for mark in ",;!?\n")
    before = clause[previous_separator + 1:hit.start]
    after = re.split(r",\s|;", clause[hit.end:limit], maxsplit=1)[0]
    matches = list(_RELATIVE_TIME.finditer(before + " " + after))
    if not matches and hit.term.calculation in {"height", "weight", "bmi"}:
        # У остальных полей того же перечисления сохраняется возрастная привязка.
        matches = [m for m in _RELATIVE_TIME.finditer(clause[:hit.start]) if m["history"]]
    if len(matches) == 1:
        return " ".join(matches[0][0].split()), bool(matches[0]["history"])
    return None, False


def repeat_context(clause: str, offset: int) -> re.Match | None:
    """Вернуть указание времени непосредственно перед повтором без названия показателя."""
    for relative in _RELATIVE_TIME.finditer(clause, 0, offset):
        if not clause[relative.end():offset].strip(" :"):
            return relative
    return None


def _laboratory_fields(hit: Match, clause: str, text: str, negated: bool) -> dict | None:
    material = _INLINE_MATERIAL.match(text)
    if material:
        text = text[material.end():]
    value_text = _LAB_STATUS_LABEL.sub("", text.lstrip(" :—–-|=("), count=1)
    prefix = re.split(r"[,;]", clause[:hit.start])[-1].strip()
    fields = _missing_fields(value_text)
    if fields is None:
        if _ABSENT.match(value_text) or any(m.end() == len(prefix) for m in _ABSENT.finditer(prefix)):
            fields = {"negated": True, "qualitative": True, "result_status": "not_detected"}
        else:
            fields = observation(hit, clause, text)
            if fields is None or negated and not fields.get("comparator"):
                return None
            if fields.get("comparator"):
                fields["negated"] = False
    if material:
        mark_specimen(fields, hit.term.label, specimen_name(material["specimen"]))
    return fields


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
    # Число нового показателя после завершённого отрицательного результата.
    independent = negated and bool(_CLOSED_NEGATION.search(clause[:hit.start]))
    negated = negated and not independent
    value_text = text.lstrip(" :—–-|=(")
    if relative := _RELATIVE_TIME.match(value_text):
        relative_end = len(text) - len(value_text) + relative.end()
        offset += relative_end
        text = text[relative_end:]
        value_text = text.lstrip(" :—–-|=(")
    if term.calculation == "lab":
        fields = _laboratory_fields(hit, clause, text, negated)
        if independent and fields is not None:
            fields.setdefault("negated", False)
        return fields
    if term.calculation in {"qt", "qtc", "heart_rate", "pulse", "systolic", "diastolic", "ecg"}:
        if term.calculation == "heart_rate":
            text = text.removeprefix(".")
        result = observation(hit, clause, text)
        if negated and term.calculation != "ecg" and not (result and result.get("comparator")):
            return None
        if result and (result.get("comparator") or independent):
            result["negated"] = False
        return result
    # В табличном экспорте единица может быть частью подписи перед числом.
    # Смещение по-прежнему считаем от оригинала для проверки пересечения с датой.
    leading = None
    if term.calculation in {"height", "weight", "bmi", "respiratory_rate", "oxygen_saturation"} and term.unit_pattern:
        leading, rest = _leading_unit(term, text)
        offset += len(text) - len(rest)
        text = rest
    value = _VALUE.match(text)
    if not value:
        return _missing_fields(value_text)
    position = offset + value.start("value")
    if incomplete_reading(text[value.end():]) or re.match(r"\s+\d", text[value.end():]):
        # Результат с разрывом посередине нельзя использовать и для расчёта ИМТ.
        return None
    if any(time.start <= position < time.end for time in times):
        return None
    amount = parse_number(value["value"])
    unit_match = term.unit_pattern.match(text, value.end()) if term.unit_pattern else None
    tail = text[unit_match.end() if unit_match else value.end() :]
    if re.match(r"\s*(?:/|[-–—]\s*\d|[.,]\d|(?:или|либо)\s+\d)", tail):
        return None
    # Не подставлять единицу по умолчанию вместо явно указанной неизвестной.
    if not unit_match and re.match(
        r"\s*(?!(?:и|при|от|на|в|за|с|по|был\w*|рост|вес|имт)\b)[а-яa-z%µμ]", tail
    ):
        return None
    explicit_unit = term.unit_requires_match or term.calculation in {"respiratory_rate", "oxygen_saturation"}
    unit = leading or (None if explicit_unit else term.unit)
    if unit_match:
        unit = normalized_unit(unit_match[0])
        if unit.startswith(("балл", "из")) or term.calculation in {"bmi", "respiratory_rate", "oxygen_saturation"}:
            unit = term.unit
        if leading and unit != leading:
            return None
    if term.calculation == "height" and not leading and unit_match is None and 1 <= amount <= 3:
        unit = "м"
    fields = {"amount": amount, "unit": unit}
    apply_comparison(fields, clause[:hit.start], value)
    if negated and not fields.get("comparator") or invalid_observation(clause):
        return None
    if fields.get("comparator") or independent:
        fields["negated"] = False
    return fields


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
        (fact.get("date"), fact.get("measurement_context"))
        for fact in facts
        if fact.get("code") == bmi.code and "amount" in fact and not fact.get("negated")
    }
    for fact in facts:
        if (
            fact.get("code") not in calculations
            or (fact.get("date"), fact.get("measurement_context")) in existing
            or fact.get("precision") not in {"day", "unknown"}
            or fact.get("negated")
            or fact.get("uncertain")
            or fact.get("review_reason")
            or fact.get("subject", "patient") != "patient"
            or fact.get("comparator")
            or "amount" not in fact
        ):
            continue
        measurements[(fact.get("date"), fact.get("author"), fact.get("measurement_context"))].append(fact)
    derived = []
    for (measured_on, _, _), entries in measurements.items():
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
                    for key in ("fragment_id", "date", "precision", "date_origin", "author", "start", "measurement_context")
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
                "respiratory_rate",
                "oxygen_saturation",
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
