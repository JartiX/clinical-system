"""Дозы препаратов, лекарственные формы и распределение приёма в течение дня."""

import re
from itertools import pairwise

from ..facts.medication import FREQUENCY as _FREQUENCY
from .dates import NUMBER, TimeMention, parse_number
from .language import has_predicate

# Единый набор шаблонов для поиска единицы и её канонической записи.
_DOSE_UNITS = {
    "мкг": r"мкг|µg|mcg|микрограмм\w*",
    "мг": r"мг|mg|миллиграмм\w*",
    "г": r"г|g|грамм\w*",
    "мл": r"мл|ml",
    "МЕ": r"ме",
    "ЕД": r"ед",
    "таб.": r"таблет\w*|табл?\.?",
    "капс.": r"капсул\w*|капс\.?",
    "кап.": r"капл\w*|кап\.?",
    "доз": r"доз\w*",
    "инг.": r"ингаляци\w*",
    "вдох.": r"вдох\w*",
}
_DOSE_RE = re.compile(
    rf"(?<![\w\d,./■])(?P<value>\d+(?:[.,]\d+)?/\d+(?:[.,]\d+)?|половин[ауеы]|{NUMBER})"
    rf"(?P<range>(?:\s*[-–—]\s*(?:{NUMBER}))+)?"
    rf"\s*(?P<unit>{'|'.join(_DOSE_UNITS.values())})"
    r"(?P<daily>\s*/\s*(?:сутки|сут|день|day)|\s+в\s+(?:сутки|день)|\s+сут(?:ки|\.)(?=\s+\d+\s*р))?(?!\w|\s*/)"
)
_SEQUENCE = re.compile(r"[-–—].*[-–—]", re.DOTALL)
_DURATION = re.compile(
    rf"(?<![\w.,/])(?P<duration>{NUMBER})\s+(?P<unit>день|дн(?:я|ей)|сут(?:ки|ок)|недел(?:ю|и|ь))(?!\w|\s+назад)"
)
_INTERVAL = re.compile(rf"\s+в\s+{_DURATION.pattern}")
_STRENGTH = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:мкг|мг|mg|mcg)\s*/\s*(?:доз\w*|вдох\w*|мл|ml)\b")
_ORAL_FORM = re.compile("|".join(_DOSE_UNITS[key] for key in ("таб.", "капс.")))
_MASS_UNIT = re.compile("|".join(_DOSE_UNITS[key] for key in ("мкг", "мг", "г")))
_MASS = rf"\d+(?:[.,]\d+)?\s*(?:{_MASS_UNIT.pattern})\b"
_ALIAS_END = re.compile(
    rf"\s*(?:\)|(?:,\s*)?(?:(?:{_ORAL_FORM.pattern})\s+)?(?:по\s+)?{_MASS}\s*\)(?!\s*{_MASS}))"
)
_DOSE_LINK = re.compile(
    r"[\s,():—–-]*(?:(?:начать|продолжить)\s+)?(?:(?:прием|принимать)\s+)?(?:по\s+)?"
)
_TRANSITION = r"(?:далее|затем|потом)"
_REGIMEN_STEP = re.compile(rf"{_TRANSITION}\s*[-–—]?\s*(?:по\s+)?")
_NEXT_STEP = re.compile(
    r"\b(?:или|либо|затем|далее|потом)\s*[-–—]?\s*(?:по\s+)?(?=\d|утром\b|вечером\b|на ночь\b)"
)
_HALF_OF_PRESCRIPTION = re.compile(
    r"\b(?:половин[ауеы]|пол|1/2)\s+(?:от\s+)?(?:назначенн\w*|прописанн\w*|рекомендованн\w*)\s+доз\w*"
)
_PREVIOUS_DOSE = re.compile(rf"\bс\s+(?P<old>{NUMBER})\s+до\s*$")
_COMPACT_DOSE = re.compile(r"(?<![\w■,./])(?P<dose>\d+(?:[.,]\d+)?\s*т)\s*/\s*(?P<when>[а-я]+)\b")


def _format_dose(match: re.Match) -> str | None:
    if _SEQUENCE.search(match["range"] or ""):
        # У последовательности из трёх и более значений нет единой разовой
        # дозы. Не выдаём последние два числа за диапазон.
        return match[0]
    unit = next(name for name, pattern in _DOSE_UNITS.items() if re.fullmatch(pattern, match["unit"]))
    value = match["value"]
    if "/" in value:
        if unit in {"таб.", "капс.", "мл"}:
            numerator, denominator = (float(part.replace(",", ".")) for part in value.split("/"))
            if not denominator:
                return None
            amount = f"{numerator / denominator:g}".replace(".", ",")
        else:
            amount = value.replace(".", ",")
    elif value.startswith("половин"):
        amount = "0,5"
    else:
        amount = str(parse_number(value)).replace(".", ",")
    if match["range"]:
        other = match["range"].strip().lstrip("-–—").strip()
        amount += "–" + str(parse_number(other)).replace(".", ",")
    return f"{amount} {unit}" + ("/сут" if match["daily"] else "")


def exclude_dose_schedules(text: str, times: list[TimeMention], *, offset=0) -> list[TimeMention]:
    """Короткая схема с явной единицей может совпасть с датой вида ДД-ММ-ГГ."""
    if not times:
        return times
    schedules = set()
    for dose in _DOSE_RE.finditer(text):
        if not _SEQUENCE.search(dose["range"] or "") or dose["unit"] in {"г", "g"}:
            continue
        if re.search(r"(?:\b(?:от|с|по|до|на)\s+|■\s*[-–—]\s*)$", text[:dose.start()]):
            continue
        numbers = text[dose.start():dose.end("range")]
        if re.fullmatch(r"\d{1,2}(?:-\d{1,2}){2}", numbers):
            schedules.add((offset + dose.start(), offset + dose.end("range")))
    return [t for t in times if (t.start, t.end) not in schedules]


def _dose_options(text: str, start: int, end: int, times: list[TimeMention], *, offset=0) -> list[re.Match]:
    """И локальное правило, и проверка предложения исключают числа из дат."""
    times = exclude_dose_schedules(text, times, offset=offset)
    return [
        match for match in _DOSE_RE.finditer(text, start, end)
        if not any(match.start() + offset < t.end and t.start < match.end() + offset for t in times)
        and not re.search(r"■\s*[-–—]\s*$", text[:match.start()])
    ]


def _dose(clause: str, start: int, end: int, times: list[TimeMention], *, name_start: int = 0) -> dict:
    strength = re.match(r"\s*\[([^\]]+)\]\s*,?\s*", clause[start:end])
    if strength:
        # В назначении «название [форма], разовая доза» значения могут различаться.
        fields = {}
        if mass := _DOSE_RE.fullmatch(strength[1].strip()):
            fields["strength"] = _format_dose(mass)
        if (actual := _DOSE_RE.match(clause, start + strength.end(), end)) and (dose := _format_dose(actual)):
            fields.update(dose=dose, dose_text=actual[0])
        return fields
    options = _dose_options(clause, start, end, times)
    if not options:
        return {}
    # У многоступенчатой схемы сохраняем массу одной формы, но не выбираем одну из доз.
    if len(options) > 2 and _DOSE_LINK.fullmatch(clause, options[0].end(), options[1].start()):
        form = _form_dose(options[0], options[1])
        if form:
            return {"strength": form["strength"], "review_reason": "meaning", "quality_issue": "dose"}
    match = next(
        (item for item in reversed(options) if re.search(r"\bдо\s*$", clause[start : item.start()])),
        options[0],
    )
    dose = _format_dose(match)
    if dose is None:
        return {}
    fields = {"dose": dose, "dose_text": match[0]}
    if old := _PREVIOUS_DOSE.search(clause[start : match.start()]):
        amount = str(parse_number(old["old"])).replace(".", ",")
        fields["prior_dose"] = amount + " " + dose.split(" ", 1)[1]
    elif match != options[0] and re.search(r"\bс\s*$", clause[start : options[0].start()]):
        fields["prior_dose"] = _format_dose(options[0])
    elif len(options) == 2 and _DOSE_LINK.fullmatch(clause, options[0].end(), options[1].start()):
        return _form_dose(*options) or _form_dose(*reversed(options)) or fields
    elif len(options) == 1 and name_start and not clause[start : match.start()].strip():
        # «Половину таблетки препарата 25 мг»: форма и масса по разным сторонам названия.
        for count in _DOSE_RE.finditer(clause, 0, name_start):
            if not clause[count.end() : name_start].strip():
                return _form_dose(match, count) or fields
    return fields


def _form_dose(strength: re.Match, count: re.Match) -> dict:
    """Масса в одной таблетке и количество таблеток. Общую массу не вычисляем."""
    if (
        _MASS_UNIT.fullmatch(strength["unit"])
        and not strength["daily"]
        and not strength["range"]
        and _ORAL_FORM.fullmatch(count["unit"])
        and (quantity := _format_dose(count))
    ):
        return {"dose": quantity, "dose_text": count[0], "strength": strength[0]}
    return {}


def _schedule(fields: dict, portion: str, times: list[TimeMention], offset: int) -> None:
    """Сохранить заданные в тексте компоненты и этапы без расчёта общей дозы."""
    if (dose := _DOSE_RE.fullmatch(fields.get("dose_text") or "")) and _SEQUENCE.search(dose["range"] or ""):
        fields.update(review_reason="meaning", quality_issue="dose")
    if fields.get("strength"):
        # Концентрация, указанная в скобках, не делает первую ступень общей разовой дозой.
        next_step = _NEXT_STEP.search(portion)
        if next_step or fields.get("quality_issue") == "dose" and not fields.get("dose_text"):
            fields.update(review_reason="meaning", quality_issue="dose")
            fields.pop("frequency", None)
            if next_step and portion[next_step.end()].isdigit():
                fields.pop("dose", None)
                fields.pop("dose_text", None)
        return
    if fields.get("prior_dose") or fields.get("dose_fraction"):
        return
    if compact := _COMPACT_DOSE.match(portion.lstrip()):
        # У одиночной буквы неоднозначная единица. Не подставляем массу и число приёмов.
        fields.update(review_reason="meaning", quality_issue="dose")
        if fields["intent"] != "mention" and _FREQUENCY.fullmatch(compact["when"]):
            fields.update(dose=compact["dose"], dose_text=compact[0], frequency=compact["when"])
        return
    doses = _dose_options(portion, 0, len(portion), times, offset=offset)
    if len(doses) < 2:
        return
    fields.update(review_reason="meaning", quality_issue="dose")
    start, end = doses[0].start(), doses[-1].end()
    # Сумму из источника не сворачиваем в одно число. Остальные схемы
    # сохраняем с последним указанием времени, если оно следует за дозой.
    compound = all(
        portion[a.end():b.start()].strip() == "+" for a, b in pairwise(doses)
    )
    if not compound:
        after = portion[end:].lstrip()
        if when := _FREQUENCY.match(after):
            end = len(portion) - len(after) + when.end()
        elif interval := _INTERVAL.match(portion, end):
            end = interval.end()
        if quantity := re.match(r"\s*№\s*\d+(?![\d■])", portion[end:]):
            end += quantity.end()
        fields.pop("frequency", None)
    text = portion[start:end]
    fields.pop("dose", None)
    fields.pop("dose_text", None)
    if len(text) <= 128 and not has_predicate(text):
        fields.update(dose=text, dose_text=text)


def _preceding_dose(clause: str, beginning: int, name: int, *, first: bool) -> int | None:
    """Доза перед названием относится к новой позиции только после разделителя."""
    for dose in _DOSE_RE.finditer(clause, beginning, name):
        if clause[dose.end():name].strip():
            continue
        prefix = clause[beginning:dose.start()]
        if first or re.search(rf"(?:[,;]|\bи)\s*(?:{_TRANSITION}\s+)?(?:по\s+)?$", prefix):
            return dose.start()
        if any(
            _FREQUENCY.fullmatch(prefix[mark.end():].strip())
            for mark in re.finditer(r",(?!\d)|\bи\b", prefix)
        ):
            return dose.start()
    return None
