"""Календарные выражения и числительные для извлечения фактов."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

_NUMBERS = {
    "ноль": 0,
    "один": 1,
    "одна": 1,
    "одну": 1,
    "одного": 1,
    "два": 2,
    "две": 2,
    "двух": 2,
    "три": 3,
    "трех": 3,
    "четыре": 4,
    "четырех": 4,
    "пять": 5,
    "пяти": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "десяти": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
    "сто": 100,
    "полтора": 1.5,
    "полторы": 1.5,
    "пол": 0.5,
}
_SMALL = "|".join(word for word, value in _NUMBERS.items() if 1 <= value <= 9)
_TENS = "|".join(word for word, value in _NUMBERS.items() if 20 <= value <= 100)
NUMBER_WORDS = rf"(?:{_TENS})(?:\s+(?:{_SMALL}))?|{'|'.join(_NUMBERS)}"
NUMBER = rf"\d{{1,5}}(?:[.,]\d+)?|{NUMBER_WORDS}"


def parse_number(value: str) -> int | float:
    if value[0].isdigit():
        number = float(value.replace(",", "."))
        return int(number) if number.is_integer() else number
    return sum(_NUMBERS[word] for word in value.split())


_MONTHS = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "ма": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
}
_MONTH = (
    r"январ[еяь]|феврал[еяь]|март[ае]?|апрел[еяь]|ма[йея]|июн[еяь]|июл[еяь]|"
    r"август[ае]?|сентябр[еяь]|октябр[еяь]|ноябр[еяь]|декабр[еяь]"
)
_SEASONS = {"вес": 3, "лет": 6, "осе": 9, "зим": 12}
_YEAR = r"(?:19|20)\d{2}"
_YEAR_SUFFIX = r"(?:\s*(?:гг?\b\.?|год(?:а|у|ом)?\b))?"
_SPAN = r"день|дн(?:я|ей|и)|сут(?:ки|ок)|недел(?:ю|и|ь|я)|месяц(?:а|ев)?|год(?:а)?|лет"
_PAST = (
    r"вчера|позавчера|сегодня|завтра|послезавтра|прошл(?:ой|ую)\s+недел\w*|прошл(?:ом|ый)\s+(?:месяц\w*|год\w*)"
)
_DATE = re.compile(
    rf"(?<!\w)(?:"
    rf"(?P<iso>{_YEAR}[-/]\d{{1,2}}[-/]\d{{1,2}})|"
    rf"(?P<dmy>\d{{1,2}}[./-]\d{{1,2}}[./-](?:{_YEAR}|\d{{2}}))(?!\d)|"
    r"(?P<compact>\d{8})|"
    r"(?:(?<=\bс\s)|(?<=\bпо\s)|(?<=\bдо\s)|(?<=\bот\s)|^)"
    r"(?P<short>(?!0+\.)\d{1,2}\.\d{2})(?![./-]\d|\s*(?:мкг|мг|г|мл|см|кг|mg|ml|g|kg|таб\w*)\b)|"
    rf"(?:(?P<day>\d{{1,2}})\s+)?(?P<month>{_MONTH})(?:\s+(?P<month_year>{_YEAR}){_YEAR_SUFFIX})?|"
    rf"(?P<season>весн(?:ой|ы|у)|лет(?:ом|а|о)|осен(?:ью|и|ь)|зим(?:ой|ы|у))"
    rf"(?:\s+(?P<season_year>{_YEAR}){_YEAR_SUFFIX})?|"
    rf"(?P<relative_amount>(?:{NUMBER})\s+)?(?P<relative_unit>{_SPAN})\s+назад|"
    rf"(?:через|спустя)\s+(?P<forward_amount>(?:{NUMBER})\s+)?(?P<forward_unit>{_SPAN})|"
    rf"(?P<past>{_PAST})|"
    rf"(?P<numeric_month>0?[1-9]|1[0-2])[./](?P<numeric_year>{_YEAR}){_YEAR_SUFFIX}|"
    rf"(?P<year>{_YEAR})(?=\s*(?:гг?\b|год[ау]?\b)|\s*[,.;)]|\s*$){_YEAR_SUFFIX}"
    r")(?!\w)"
)
_ROUGH = re.compile(r"(?:примерно|около|приблизительно)\s*$")


@dataclass(frozen=True)
class TimeMention:
    start: int
    end: int
    value: date | None
    precision: str
    approximate: bool = False


def _implicit_year(month: int, day: int | None, anchor: date | None, future: bool) -> int | None:
    if not anchor:
        return None
    before_anchor = (month, day or anchor.day) < (anchor.month, anchor.day)
    if future:
        return anchor.year + before_anchor
    return anchor.year - (month > anchor.month)


def _calendar_months(value: date, months: int) -> date:
    year, month = divmod(value.year * 12 + value.month - 1 + months, 12)
    return date(year, month + 1, min(value.day, monthrange(year, month + 1)[1]))


def _relative(value: date, amount: float, unit: str, sign: int) -> tuple[date, str]:
    if unit.startswith(("месяц", "год", "лет")):
        months = sign * amount * (1 if unit.startswith("месяц") else 12)
        if int(months) != months:
            shifted = value + timedelta(days=months * 30)
            return shifted.replace(day=1), "month"
        shifted = _calendar_months(value, int(months))
        if unit.startswith("месяц") or abs(months) % 12:
            return shifted.replace(day=1), "month"
        return shifted.replace(month=1, day=1), "year"
    shift = amount * (7 if unit.startswith("недел") else 1)
    return value + timedelta(days=sign * shift), "day"


def _date_value(match: re.Match, anchor: date | None, prefer_future: bool) -> tuple[date | None, str]:
    if match["iso"]:
        year, month, day = map(int, re.split("[-/]", match["iso"]))
        return date(year, month, day), "day"
    if match["dmy"]:
        day, month, year = map(int, re.split(r"[./-]", match["dmy"]))
        if year < 100:
            max_year = anchor.year if anchor else 2049
            year += 2000 if year <= max_year % 100 else 1900
        return date(year, month, day), "day"
    if match["compact"]:
        digits = match["compact"]
        if 1900 <= int(digits[:4]) <= 2100 and 1 <= int(digits[4:6]) <= 12:
            return date(int(digits[:4]), int(digits[4:6]), int(digits[6:])), "day"
        if not 1900 <= int(digits[4:]) <= 2100:
            return None, "unknown"
        return date(int(digits[4:]), int(digits[2:4]), int(digits[:2])), "day"
    if match["short"]:
        day, month = map(int, match["short"].split("."))
        year = _implicit_year(month, day, anchor, prefer_future)
        return (date(year, month, day), "day") if year else (None, "unknown")
    if match["month"] or match["season"]:
        if match["month"]:
            month = next(number for stem, number in _MONTHS.items() if match["month"].startswith(stem))
            year = (
                int(match["month_year"])
                if match["month_year"]
                else _implicit_year(
                    month,
                    int(match["day"]) if match["day"] else None,
                    anchor,
                    prefer_future,
                )
            )
        else:
            month = _SEASONS[match["season"][:3]]
            year = (
                int(match["season_year"])
                if match["season_year"]
                else _implicit_year(month, None, anchor, prefer_future)
            )
        return (
            date(year, month, int(match["day"] or 1)) if year else None,
            "day" if match["day"] else "month",
        )
    if match["numeric_month"]:
        return date(int(match["numeric_year"]), int(match["numeric_month"]), 1), "month"
    if match["year"]:
        return date(int(match["year"]), 1, 1), "year"
    if anchor and (match["relative_unit"] or match["forward_unit"]):
        unit = match["relative_unit"] or match["forward_unit"]
        amount = parse_number((match["relative_amount"] or match["forward_amount"] or "1").strip())
        return _relative(anchor, amount, unit, -1 if match["relative_unit"] else 1)
    if anchor and match["past"]:
        if match["past"].startswith("прошл"):
            unit = match["past"].split()[-1]
            return _relative(anchor, 1, unit, -1)
        offset = {"позавчера": 2, "вчера": 1, "сегодня": 0, "завтра": -1, "послезавтра": -2}[match["past"]]
        return anchor - timedelta(days=offset), "day"
    return None, "unknown"


def find_time_mentions(
    text: str, anchor: date | None, *, prefer_future: bool = False, narrative_anchor: date | None = None
) -> list[TimeMention]:
    """Вернуть календарные опоры в пределах строки в порядке появления."""
    mentions = []
    for match in _DATE.finditer(text):
        if match[0] == "через день" and text[: match.start()].strip():
            # В конце назначения это частота, в начале следующей фразы — сдвиг.
            continue
        approximate = bool(match["season"] or _ROUGH.search(text[: match.start()]))
        relative_to = anchor
        if match["forward_unit"]:
            relative_to = narrative_anchor
            if relative_to is None and not re.match(r"\s+после\b", text[match.end() :]):
                relative_to = anchor
        try:
            value, precision = _date_value(match, relative_to, prefer_future)
        except (ValueError, OverflowError):
            value, precision = None, "unknown"
        mentions.append(
            TimeMention(match.start(), match.end(), value, precision if value else "unknown", approximate)
        )
        if value and precision == "day" and not match["forward_unit"]:
            narrative_anchor = value
    return mentions
