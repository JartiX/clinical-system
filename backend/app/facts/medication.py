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


# Время приёма сохраняем дословно. Число приёмов из перечисления не выводим.
_DAILY_COUNT = (
    r"(?:(?P<count>[0-9]{1,2})\s*(?:р\.?|раз(?:а)?)\s*(?:в|[/\\])\s*(?:день|сутки|сут|д)"
    r"|(?P<word>дважды|трижды)\s+в\s+(?:день|сутки))"
)
_TIME = (
    r"(?:утром?|вечер(?:ом)?|дн[её]м|(?:в\s+)?обед|на\s+ночь|н/\s*н(?:очь)?|"
    r"каждое\s+утро|каждый\s+вечер|в\s+(?:[01]?\d|2[0-3]):[0-5]\d)"
)
_TIMES = rf"{_TIME}(?:(?:\s*[,/]\s*|\s+(?:и\s+)?){_TIME}){{0,5}}"
_SLOT = rf"(?:{_TIME}|день)"
_SLOTS = rf"{_SLOT}(?:\s*[,/]\s*{_SLOT}){{0,5}}"
_WITH_TIME = rf"(?:\s*\(\s*(?:{_SLOTS}|{_TIMES})\s*\)|[ ,]+{_TIMES})?"
_DAILY = re.compile(_DAILY_COUNT + _WITH_TIME, re.IGNORECASE)
_AS_NEEDED = r"по\s+(?:потребности|необходимости|требованию)"
# На этапе извлечения берём целиком диапазон или условие. Для сравнения
# подходит только безусловное число, совпадающее со всей записью.
FREQUENCY = re.compile(
    rf"(?<![/■])\b(?:(?:(?:от\s+)?\d+\s*(?:[-–—]|до)\s*|(?:до|около|примерно|не\s+(?:более|менее|чаще))\s+)?"
    rf"{_DAILY_COUNT}{_WITH_TIME}(?:[ ,]+(?:или\s+)?{_AS_NEEDED})?|{_AS_NEEDED}|ежедневно|{_TIMES}|"
    r"[хx×]\s*\d{1,2}\s*р(?:аза?)?(?!\s*(?:в|/))|не\s*регулярно|через\s+день)(?!\w)",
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
    # При сравнении курсов одинаковая кратность не отменяет разницу во времени.
    count = daily_count(value)
    if count and (time := re.search(rf"(?<=\(){_SLOTS}|{_TIMES}", value, re.IGNORECASE)):
        return f"{count} {time[0].casefold()}"
    return count or value


def historical_interval(item: dict) -> bool:
    """Прошлый приём можно сопоставлять по календарю только при явных границах."""
    return bool(
        item.get("intake_period") == "past"
        and item.get("date_origin") != "document"
        and item.get("date")
        and item.get("end_date")
        and item.get("precision") == "day"
        and item.get("end_precision", "day") == "day"
        and not item.get("date_approximate")
        and item["date"] <= item["end_date"]
    )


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
