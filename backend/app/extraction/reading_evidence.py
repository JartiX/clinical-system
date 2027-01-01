"""Проверка единичной числовой записи, для которой нет кода в справочнике."""

import re
from dataclasses import dataclass

from .language import has_predicate, language
from .measurement_values import missing_measurement
from .measurements import (
    _COMPARISON,
    _NUMBER,
    _PLAN,
    invalid_observation,
    normalized_comparator,
    normalized_unit,
)
from .model_context import has_negation
from .term_discovery import exact_term, is_concept_name
from .term_matching import _fold
from .term_text import valid_unit

_WORD = r"[а-яёa-z][а-яёa-z0-9]*(?:[-–][а-яёa-z][а-яёa-z0-9]*)*"
_LABEL = rf"(?P<label>{_WORD}(?:\s+{_WORD}){{0,5}}?)"
_AMOUNT = rf"(?P<cmp>{_COMPARISON}|до\b)?\s*(?P<number>{_NUMBER})(?![\d]|[.,]\d)"
_UNIT = r"(?P<unit>[\w°%µμ²³⁹¹^/.\s]{1,32}?)"
_SEPARATOR = r"(?:\s*[:=|]\s*|\s+[—–-]\s+|\s+)"
_LAYOUTS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"{_LABEL}{_SEPARATOR}{_AMOUNT}\s*{_UNIT}",
    rf"{_LABEL}\s*[,|]\s*{_UNIT}{_SEPARATOR}{_AMOUNT}",
    rf"{_LABEL}\s*\(\s*{_UNIT}\s*\)\s*[:=|]?\s*{_AMOUNT}",
    rf"{_LABEL}\s+(?P<unit>(?:в\s+мин\.?|/мин|°[сcf]|%|[\wµμ⁹¹²^]+/[\wµμ]+)){_SEPARATOR}{_AMOUNT}",
    rf"{_AMOUNT}\s*{_UNIT}{_SEPARATOR}{_LABEL}",
))
_PER_MINUTE = re.compile(r"(?:в\s+|(?:1\s*)?/\s*)мин\.?", re.IGNORECASE)
_NOT_RESULT = re.compile(
    r"\b(?:примерно|около|референс\w*|пример|доз\w*|раствор\w*|отказ\w*|раза?)\b"
)
_STATUS_WITHOUT_OBJECT = re.compile(
    r"^(?:отриц\.?|полож\.?|отрицательн\w*|положительн\w*)(?:\s+(?:справа|слева|с\s+\w+\s+сторон\w*))?$"
)
_NUMERIC_FIELD = re.compile(rf"^{_LABEL}{_SEPARATOR}{_AMOUNT}|^[^:;]+[<>≤≥]\s*$", re.IGNORECASE)


def _unit(value: str, *, explicit: bool = False) -> str | None:
    """Распознаём размерность, не превращая дозы, сроки и давление в новый анализ."""
    if _PER_MINUTE.fullmatch(value):
        return "1/мин"
    # Заглавная буква в бланке не равнозначна строчной секунде.
    if value in {"С", "C", "°C", "°С", "°F"}:
        return value
    if not valid_unit(value):
        return None
    unit = normalized_unit(value)
    if explicit:
        # При проверке уже названного показателя сверяем единицу с цитатой.
        # Свободный поиск требует более узкого набора, чтобы не подбирать дозы.
        return unit
    if re.fullmatch(r"%|балл(?:а|ов)?|кг|[см]?м|[мкu]?[вv]|гц|hz|мс|мм/ч|уд/мин|bpm", unit):
        return unit
    # Даже синтаксически допустимая единица может быть дозой или концентрацией раствора.
    numerator, _, denominator = unit.partition("/")
    if denominator in {"л", "дл", "l", "dl"} and re.fullmatch(
        r"10⁹|10¹²|[а-яa-z]*(?:г|g|моль|mol|ед|ме|iu|кат|kat)|u", numerator, re.IGNORECASE
    ):
        return unit
    if denominator in {"моль", "mol"} and numerator.endswith(("моль", "mol")):
        return unit
    return None


@dataclass(frozen=True)
class _Reading:
    label: str
    position: int
    amount: float
    unit: str
    raw_unit: str
    comparator: str | None


def _reading(quote: str, *, explicit: bool = False) -> _Reading | None:
    if not quote or len(quote) > 160 or re.search(r"[\n\r?■]", quote):
        return None
    text = quote.strip().removesuffix(";").removesuffix(".").rstrip()
    folded = _fold(text)
    if (
        invalid_observation(folded) or missing_measurement(folded)
        or _NOT_RESULT.search(folded) or language()["uncertainty"].search(folded)
    ):
        return None
    for layout in _LAYOUTS:
        match = layout.fullmatch(text)
        if not match or not (unit := _unit(match["unit"].strip(), explicit=explicit)):
            continue
        label = match["label"]
        if any(language()["therapy_category"].fullmatch(_fold(word)) for word in label.split()):
            continue
        label_text = _fold(label)
        if _PLAN.search(label_text + " ") or has_predicate(label_text) or not is_concept_name(label, "measurement"):
            continue
        try:
            position, _ = exact_term(label, quote)
        except ValueError:
            continue
        comparison = _fold(match["cmp"]) if match["cmp"] else None
        return _Reading(
            label, position, float(match["number"].replace(",", ".")), unit, match["unit"].strip(),
            "≤" if comparison == "до" else normalized_comparator(comparison) if comparison else None,
        )
    return None


def reading_from_quote(quote: str) -> dict | None:
    """Положение термина отсчитывается от исходной цитаты, включая начальные пробелы."""
    reading = _reading(quote)
    if not reading:
        return None
    return {
        "fact_type": "measurement", "code": None, "label": reading.label,
        "term_candidate": reading.label, "term_position": reading.position,
        "amount": reading.amount, "unit": reading.unit, "review_reason": "meaning",
        **({"comparator": reading.comparator} if reading.comparator else {}),
    }


def qualitative_result(phrase: str) -> bool:
    """Сохранить полное описание результата, у которого есть названный объект."""
    literal = phrase.strip(" .;")
    numeric = _NUMERIC_FIELD.match(literal)
    if numeric and (not numeric["label"] or is_concept_name(numeric["label"], "measurement")):
        # Неразобранное число или предел не превращается в качественный результат.
        return False
    return bool(literal) and literal[0].isalpha() and not (
        missing_measurement(literal) or _STATUS_WITHOUT_OBJECT.fullmatch(literal)
    )


def verified_reading_unit(
    quote: str, left: int, right: int, amount: float | None, unit: str | None,
) -> re.Pattern:
    """Проверить предложение строго на границах названного показателя, не подбирая соседнее число."""
    if not unit or amount is None or isinstance(amount, bool) or not 0 <= left < right <= len(quote):
        raise ValueError()
    # В одной строке могут соседствовать несколько анализов. Якорь уже найден
    # в исходной цитате. Не отрезаем сравнение, отрицание или часть числа.
    reading = _reading(quote, explicit=True)
    if not reading:
        prefix = _fold(quote[:left])
        if (
            invalid_observation(_fold(quote)) or _PLAN.search(prefix.rstrip(" :;|") + " ") or has_negation(prefix)
            or language()["uncertainty"].search(prefix) or _NOT_RESULT.search(prefix)
            or prefix.strip() and not prefix.rstrip().endswith((":", ",", ";", "|"))
        ):
            raise ValueError()
        reading = _reading(quote[left:], explicit=True)
        if not reading:
            segment = re.split(r";|,\s+(?=[а-яёa-z])", quote[right:], maxsplit=1, flags=re.IGNORECASE)[0]
            reading = _reading(quote[left:right] + segment, explicit=True)
        if not reading or reading.position:
            raise ValueError()
    elif reading.position != left:
        raise ValueError()
    if (
        reading.label != quote[left:right] or reading.comparator or reading.amount != amount
        or reading.unit != _unit(unit, explicit=True)
    ):
        raise ValueError()
    return re.compile(r"\s*" + re.escape(_fold(reading.raw_unit)) + r"(?![\w/²³^]|\s*[/^])")
