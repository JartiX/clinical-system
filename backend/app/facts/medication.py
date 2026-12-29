"""Сопоставимые величины из явных записей о назначении и приёме."""

import re
from decimal import Decimal

ACTIVE_ACTIONS = {"start", "change", "taking", "prescribed"}
_DOSE = re.compile(
    r"(?P<amount>\d+(?:[.,]\d+)?)\s*(?P<unit>мкг|мг|г|mcg|mg|g|мл|таб\.|капс\.|кап\.|ед|ме|доз|инг\.|вдох\.)"
    r"(?P<daily>\s*/\s*(?:сут\.?|сутки|день|day))?"
)
_UNIT_FACTORS = {"мкг": 1, "мг": 1000, "г": 1000000, "mcg": 1, "mg": 1000, "g": 1000000}


def dose_key(value: str) -> tuple[str, bool, Decimal] | str:
    text = " ".join(value.casefold().split())
    if match := _DOSE.fullmatch(text):
        factor = _UNIT_FACTORS.get(match["unit"])
        unit = "мкг" if factor else match["unit"]
        return unit, bool(match["daily"]), Decimal(match["amount"].replace(",", ".")) * (factor or 1)
    return text


# Берём только явно указанное число приёмов в сутки. Слова о времени суток
# и свободные пояснения к режиму остаются в источнике.
_DAILY_COUNT = (
    r"(?:(?P<count>[0-9]{1,2})\s*(?:р\.?|раз(?:а)?)\s*(?:в|/)\s*(?:день|сутки|сут|д)"
    r"|(?P<word>дважды|трижды)\s+в\s+(?:день|сутки))"
)
_DAILY = re.compile(_DAILY_COUNT, re.IGNORECASE)
_AS_NEEDED = r"по\s+(?:потребности|необходимости|требованию)"
# На этапе извлечения берём целиком диапазон или условие. Для сравнения
# подходит только безусловное число, совпадающее со всей записью.
FREQUENCY = re.compile(
    rf"\b(?:(?:(?:от\s+)?\d+\s*(?:[-–—]|до)\s*|(?:до|около|примерно|не\s+(?:более|менее|чаще))\s+)?"
    rf"{_DAILY_COUNT}(?:[ ,]+(?:или\s+)?{_AS_NEEDED})?|{_AS_NEEDED}|ежедневно|утром|вечером|"
    r"каждое\s+утро|каждый\s+вечер|на\s+ночь|не\s*регулярно|через\s+день)\b",
    re.IGNORECASE,
)


def daily_count(value: str | None, quotes=()) -> int | None:
    if value and (match := _DAILY.fullmatch(value.strip())):
        # У старых фактов поле могло содержать только часть фразы из источника.
        for quote in quotes:
            for full in FREQUENCY.finditer(quote):
                if _DAILY.search(full[0]) and not _DAILY.fullmatch(full[0]):
                    return None
        if match["count"]:
            return int(match["count"]) or None
        return {"дважды": 2, "трижды": 3}[match["word"].casefold()]
    return None


def frequency_key(value: str) -> int | str:
    return daily_count(value) or value


def medication_state(item: dict) -> bool | None:
    """Отрицание назначения или отмены ничего не доказывает о фактическом приёме."""
    action = item.get("action")
    if item.get("intent") not in {"actual", "prescription"} or item.get("uncertain"):
        return None
    if action == "not_taking":
        return False if item["intent"] == "actual" else None
    if item.get("negated"):
        return None
    if action in ACTIVE_ACTIONS:
        return True
    if action == "stop":
        return False
    return None
