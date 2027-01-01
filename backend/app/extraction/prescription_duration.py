"""Дословный срок одного назначения и явно указанное число дней."""

import re

from .dates import NUMBER, parse_number

_DAY = r"день|дн(?:я|ей|\.?)|сут(?:ки|ок|\.)"
_WEEK = r"недел(?:ю|и|ь)|нед\.?"
_UNIT = rf"{_DAY}|{_WEEK}|месяц(?:а|ев)?|мес\.?|год(?:а)?|лет"
_AMOUNT = rf"(?:{NUMBER})"
_PERIOD = rf"(?:(?:от\s+)?{_AMOUNT}\s*(?:[-–—]|до)\s*)?{_AMOUNT}\s*(?:{_UNIT})"
_SINGLE = r"день|сутки|неделю|месяц|год"
_HEADER = re.compile(
    r"[\s•*—–-]*(?:\d+[.)]\s*)?(?:таблетк[аи]|капсул[аы]|табл?\.?|капс\.?|раствор|"
    r"препараты|назначения|терапия|лечение|курс(?:\s+лечения)?|план\s+(?:терапии|лечения))"
    rf"\s*\(\s*(?:на\s+)?(?P<period>{_PERIOD}|{_SINGLE})\s*\)\s*[:=]?\s*",
    re.IGNORECASE,
)
_EXPLICIT_DAYS = re.compile(rf"(?P<count>{NUMBER})\s*(?P<unit>{_DAY}|{_WEEK})", re.IGNORECASE)
_INSTRUCTION = re.compile(
    rf"(?<![\w.,/])(?P<period>{_PERIOD}|(?<=на\s)(?:{_SINGLE}))(?!\w|\s+назад)",
    re.IGNORECASE,
)
_NOT_DURATION = re.compile(
    r"(?:\b(?:через|спустя|прошло|прошли|за|до|около|примерно|в|каждые|раз|ранее|после|контроль|"
    r"повторно|возраст|старше|младше|более|менее|от)|[-–—])\s*$"
)


def heading_duration(text: str) -> str | None:
    """Срок в скобках у подписи. Свободный анамнез за заголовок не принимаем."""
    match = _HEADER.fullmatch(text)
    return match["period"] if match else None


def explicit_days(text: str | None) -> int | None:
    """Интервал и календарные месяцы не подменяем числом дней."""
    if not text:
        return None
    value = text.strip().lower().replace("ё", "е")
    if value in ("день", "сутки"):
        return 1
    if value == "неделю":
        return 7
    if match := _EXPLICIT_DAYS.fullmatch(value):
        count = parse_number(match["count"]) * (7 if match["unit"].startswith("нед") else 1)
        if count >= 1 and int(count) == count:
            return int(count)
    return None


def prescription_duration(prefix: str, portion: str, fields: dict) -> None:
    """Не распространяем срок отдельной ступени или контрольного визита на весь курс."""
    header = heading_duration(prefix)
    matches = [item for item in _INSTRUCTION.finditer(portion) if not _NOT_DURATION.search(portion[:item.start()])]
    staged = fields.get("quality_issue") == "dose" or re.search(r"\b(?:далее|затем|потом|либо|или)\b", portion)
    if len(matches) > 1 or (header and matches and matches[0]["period"] != header):
        fields.update(review_reason="meaning", quality_issue="dose")
        return
    if staged:
        return
    value = header or (matches[0]["period"] if matches else None)
    if value and len(value) <= 128:
        fields["duration_text"] = value
        if days := explicit_days(value):
            fields["duration_days"] = days
