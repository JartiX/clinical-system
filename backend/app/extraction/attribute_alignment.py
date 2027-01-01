"""Сверка числовых полей с дословной цитатой и независимым локальным разбором."""

import re

from pydantic import ValidationError

from ..facts.schema import Fields
from .catalog import Term, terms
from .dates import find_time_mentions
from .dosage import _DOSE_RE
from .measurement_values import _measurement_fields, reading_context
from .measurements import normalized_unit
from .series import split_series
from .term_matching import _fold, _matches, normalize_candidate

_DECIMAL = re.compile(r"[0-9]{1,7},[0-9]{1,7}")
_VITAL = {"heart_rate", "pulse", "systolic", "diastolic", "respiratory_rate", "oxygen_saturation"}
_DATED_REPORT = re.compile(
    r"\s+(?:по|согласно)\s+(?:[а-я]+\s+){0,2}(?:бланку|протоколу|заключению|анализу)\s+от\s*"
)


def _candidate(fields: Fields, context: list[dict]) -> dict | None:
    """Код определяется по названию. Повторные и спорные записи не разрешаем по сходству."""
    code, _ = normalize_candidate(fields.fact_type, fields.label)
    if not code or fields.code not in (None, code):
        return None
    same = [
        item for item in context
        if item.get("fact_type") == fields.fact_type and item.get("code") == code
    ]
    if len(same) != 1:
        return None
    item = same[0]
    if (
        item.get("author") != fields.author or item.get("subject", "patient") != "patient"
        or item.get("review_reason") or item.get("derived") or item.get("comparator")
        or item.get("missing") or item.get("uncertain") or item.get("negated")
        or fields.negated or fields.uncertain
    ):
        return None
    if fields.date and item.get("date") != fields.date.isoformat():
        return None
    return item


def _same_unit(term: Term, left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    if normalized_unit(left) == normalized_unit(right):
        return True
    # Только в этих группах варианты из словаря означают одну и ту же единицу.
    # Для величин с несколькими масштабами (например, г и кг) пересчёта нет.
    return bool(
        term.calculation in _VITAL | {"bmi"} and term.unit_pattern
        and term.unit_pattern.fullmatch(_fold(left).rstrip("."))
        and term.unit_pattern.fullmatch(_fold(right).rstrip("."))
    )


def matched_measurement(fields: Fields, quote: str, context: list[dict]) -> dict | None:
    """Вернуть именно локальную запись после проверки числа, показателя и единицы в цитате."""
    if (
        fields.fact_type != "measurement" or fields.amount is None or not fields.unit
        or not quote or "■" in quote or "?" in quote
    ):
        return None
    item = _candidate(fields, context)
    if not item or item.get("amount") != fields.amount or item.get("unit_inferred") or item.get("measurement_context"):
        return None
    term = next((t for t in terms() if t.fact_type == "measurement" and t.code == item["code"]), None)
    if not term or not _same_unit(term, item.get("unit"), fields.unit):
        return None

    text = _fold(quote)
    matches = _matches(text)
    readings = [
        (i, hit) for i, hit in enumerate(matches)
        if hit.term.code == term.code
        or (term.calculation == "diastolic" and hit.term.calculation == "systolic")
    ]
    if len(readings) != 1:
        return None
    index, hit = readings[0]
    end = matches[index + 1].start if index + 1 < len(matches) else len(text)
    segment = text[hit.end:end]
    # В одной записи давления порядок чисел задаёт, к какому полю они относятся.
    paired = hit.term.calculation == "systolic" and "/" in segment
    if len(re.findall(r"\d+(?:[.,]\d+)?", segment)) != (2 if paired else 1):
        return None
    if not term.unit_pattern or not any(
        m.start() == 0 or not segment[m.start() - 1].isalpha()
        for m in term.unit_pattern.finditer(segment)
    ):
        return None
    value = _measurement_fields(text, hit, False, find_time_mentions(text, None), end)
    if not value or value.get("comparator") or value.get("unit_inferred"):
        return None
    key = "diastolic" if hit.term.code != term.code else "amount"
    if value.get(key) != fields.amount or not _same_unit(term, value.get("unit"), fields.unit):
        return None
    return item


def exact_measurement(fields: Fields, terms: list, text: str, dates: list, context: list[dict]) -> bool:
    """Модель может предложить точное число только после того же разбора, что и правила."""
    entries = []
    repeated = {position for position, _, _ in split_series(text, terms)}
    for index, hit in enumerate(terms):
        if hit.term.fact_type != "measurement" or hit.term.code != fields.code:
            continue
        end = terms[index + 1].start if index + 1 < len(terms) else len(text)
        if hit.start in repeated or reading_context(text, hit, end)[0] or any(
            item.get("amount") == fields.amount and (
                item.get("code") == fields.code and item.get("measurement_context")
                or item.get("specimen") and item["label"] == f"{hit.term.label} ({item['specimen']})"
            )
            for item in context
        ):
            # Усечённая цитата не отменяет время замера или материал из локального контекста.
            continue
        value_text = text
        if hit.term.calculation == "lab":
            report_date = next((
                d for d in dates if hit.end < d.start < end and d.precision == "day" and d.value
                and _DATED_REPORT.fullmatch(text[hit.end:d.start])
            ), None)
            if report_date:
                # Пропускаем указание на бланк, сохраняя исходные смещения даты и результата.
                value_text = text[:hit.end] + " " * (report_date.start - hit.end) + text[report_date.start:]
        value = _measurement_fields(value_text, hit, False, dates, end)
        if (
            value and value.get("amount") == fields.amount and not value.get("comparator")
            and not value.get("review_reason") and not value.get("specimen")
            and (
                fields.unit is None
                or not value.get("unit_inferred") and _same_unit(hit.term, value.get("unit"), fields.unit)
            )
        ):
            entries.append(value)
    return len(entries) == 1


def _literal_dose(fields: Fields, quote: str, context: list[dict]) -> str | None:
    """Разрешаем различия пробелов и десятичного разделителя, но не единицы или режима."""
    item = _candidate(fields, context)
    if not item or not fields.dose or not item.get("dose_text"):
        return None
    if fields.action != item.get("action") or fields.intent not in (None, item.get("intent")):
        return None
    text = _fold(quote)
    meds = [hit for hit in _matches(text) if hit.term.fact_type == "medication"]
    doses = list(_DOSE_RE.finditer(text))
    if len(meds) != 1 or meds[0].term.code != item["code"] or len(doses) != 1:
        return None
    literal = doses[0][0]
    if literal != _fold(item["dose_text"]):
        return None
    proposed = _DOSE_RE.fullmatch(_fold(fields.dose))
    if not proposed or not re.fullmatch(r"\d+(?:[.,]\d+)?", proposed["value"]):
        return None
    if proposed["value"].replace(",", ".") != doses[0]["value"].replace(",", "."):
        return None
    if any(proposed[k] != doses[0][k] for k in ("unit", "range", "daily")):
        return None
    return literal


def align_fields(attrs: dict, kind: str, quote: str, context: list[dict]) -> dict:
    """Исправить только доказуемое различие записи, сохранив исходный ответ без изменений."""
    if kind not in {"measurement", "medication"} or "■" in quote or "?" in quote:
        return attrs
    result = attrs
    amount = attrs.get("amount")
    if kind == "measurement" and isinstance(amount, str) and _DECIMAL.fullmatch(amount):
        token = rf"(?<![\w.,/<>≤≥±+−-]){re.escape(amount)}(?![\d]|[.,/]\d)"
        if len(re.findall(token, quote)) == 1:
            result = {**attrs, "amount": float(amount.replace(",", "."))}
    if not context:
        return result
    try:
        fields = Fields.model_validate({**result, "fact_type": kind})
    except ValidationError:
        return result
    if kind == "measurement":
        matched = matched_measurement(fields, quote, context)
        if matched and matched["unit"] != fields.unit:
            return {**result, "unit": matched["unit"]}
    elif fields.dose:
        dose = _literal_dose(fields, quote, context)
        if dose and dose != fields.dose:
            return {**result, "dose": dose}
    return result
