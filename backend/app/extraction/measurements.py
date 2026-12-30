"""Числовые наблюдения и сравнение с границами, указанными в самом документе."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ..morphology import analyzer
from .dates import find_time_mentions, parse_number
from .language import boundaries, person_cases, reported_author, speaker, subject_of

if TYPE_CHECKING:
    from .catalog import Term
    from .term_matching import Match


_NUMBER = r"\d{1,7}(?:[.,]\d{1,7})?"
_SEPARATOR = r"[\s:=|—–]*(?:-\s+)?"
_DECIMAL_INTERVAL = re.compile(r"(?<![\d.])\d+\.\d+\s*[-–—−]\s*\d+\.\d+(?![\d.])")
_VALUE = re.compile(
    rf"{_SEPARATOR}(?:(?:состав(?:ил\w*|ляет)|повышен\w*|понижен\w*|снижен\w*|был[аио]?)\s+)?"
    rf"(?:до\s+)?(?P<cmp>[<>≤≥])?\s*(?P<value>{_NUMBER})(?!\d|[.,]\d)"
)
_PRESSURE = re.compile(
    rf"{_SEPARATOR}(?:(?:вечером|утром|было|составило|справа|слева)\s+)?(?:до\s+)?"
    r"(?P<high>\d{2,3})\s*(?:[/\\]|на)\s*(?P<low>\d{2,3})(?!\d|[.,/]\d)"
)
_QT_PAIR = re.compile(rf"{_SEPARATOR}(?P<qt>{_NUMBER})\s*/\s*(?P<qtc>{_NUMBER})(?!\d|[.,/]\d)")
_DISCARDED = re.compile(
    r"\b(?:недостоверн\w*|аннулирован\w*|ошибочн\w*|неверн\w*|опечатк\w*|образец|пример\s+заполнения|"
    r"шаблон\w*|гипотетическ\w*|(?:план|цель)(?=\s*[:=])|целевые\s+значения|не\s+подтвержден\w*|"
    r"измерить|контролировать|сдать|рекомендовано\s+измерение|целев\w*\s+(?:ад|чсс|пульс))\b"
)
_REFERENCE = re.compile(
    r"[\s,|]*(?P<bracket>[\[(])?\s*(?:(?:норма|реф(?:еренс\w*)?\.?"
    r"(?:\s+(?:интервал\w*|значени\w*|границ\w*))?)\s*[:=]?\s*)?[\[(]?\s*"
    rf"(?P<ref>(?:от\s+)?(?P<low>{_NUMBER})\s*(?:[-–—−]|до)\s*(?P<high>{_NUMBER})|"
    rf"(?P<op><=|>=|[<>≤≥]|менее|более|до)\s*(?P<limit>{_NUMBER}))"
    r"(?!\d|[.,/]\d|\s*[-–—]\s*\d)(?P<unit>\s*(?:%|(?:[xх×*]\s*)?10(?:\^?\d+|⁹|¹²)\s*/\s*[лl]|"
    r"[а-яa-zµμ]+\s*/\s*[а-яa-z]+|[а-яa-zµμ]+(?=[\])])))?(?!\w)"
)
_PLAN = re.compile(
    r"\b(?:целев\w*|цель|добиться|поддерживать|снизить|повысить|план\w*|измерить|"
    r"сдать|контроль|контролировать|рекоменду\w*|если|норм[аеы]|исключить)\s+(?:\w+\s+){0,3}$|\bпри\s+$"
)
_UNITS = {
    "cm": "см",
    "m": "м",
    "g": "г",
    "kg": "кг",
    "mg/l": "мг/л",
    "mg/dl": "мг/дл",
    "mmol/mol": "ммоль/моль",
    "mmol/l": "ммоль/л",
    "umol/l": "мкмоль/л",
    "ng/ml": "нг/мл",
    "g/l": "г/л",
    "g/dl": "г/дл",
    "ms": "мс",
    "мсек": "мс",
    "s": "с",
    "сек": "с",
    "u/l": "Ед/л",
    "mm/h": "мм/ч",
    "мм/час": "мм/ч",
    "miu/l": "мМЕ/л",
    "мме/л": "мМЕ/л",
    "мкме/мл": "мкМЕ/мл",
    "ед/л": "Ед/л",
    "мед/л": "мЕд/л",
    "мкед/мл": "мкЕд/мл",
}


def normalized_unit(text: str) -> str:
    raw = re.sub(r"\s+", "", text.lower()).replace("µ", "u").replace("μ", "u")
    if re.fullmatch(r"[xх×*]?10(?:\^?(?:9|12)|⁹|¹²)/[лl]", raw):
        return "10¹²/л" if "12" in raw or "¹²" in raw else "10⁹/л"
    return _UNITS.get(raw, raw)


def mask_decimal_intervals(text: str) -> str:
    """В диапазоне 3.10-5.50 часть 10-5.50 похожа на календарную дату."""
    return _DECIMAL_INTERVAL.sub(lambda m: " " * len(m[0]), text)


def reference_status(value: dict) -> str:
    """Односторонние строгие ограничения не включают саму границу."""
    amount = value.get("amount")
    low, high = value.get("reference_low"), value.get("reference_high")
    if (
        amount is None
        or value.get("negated")
        or value.get("comparator")
        or value.get("uncertain")
        or not value.get("unit")
        or not value.get("reference_unit")
        or normalized_unit(value["unit"]) != normalized_unit(value["reference_unit"])
        or (low is None and high is None)
        or (low is not None and high is not None and low > high)
    ):
        return "unknown"
    op = value.get("reference_comparator")
    if low is not None and (amount < low or (amount == low and op == ">")):
        return "below"
    if high is not None and (amount > high or (amount == high and op == "<")):
        return "above"
    return "within"


def _add_reference(fields: dict, match: re.Match) -> None:
    tail = match.string[match.end() :].lstrip(" \t)]|,;")
    if re.match(r"(?::|<br\b|(?:у|для)\s+|муж\w*|жен\w*|дет\w*|взросл\w*|[\[(]?\s*\d+(?:[.,]\d+)?\s*[-–—])", tail):
        # Нельзя выбрать применимую группу из нескольких возрастных или половых норм.
        fields["reference_status"] = "unknown"
        return
    low, high, op = None, None, match["op"]
    if op:
        op = {"менее": "<", "более": ">", "до": "≤", "<=": "≤", ">=": "≥"}.get(op, op)
        if op in {"<", "≤"}:
            high = parse_number(match["limit"])
        else:
            low = parse_number(match["limit"])
        fields["reference_comparator"] = op
    else:
        low, high = parse_number(match["low"]), parse_number(match["high"])
    fields.update(
        reference_text=match["ref"] + (match["unit"] or ""),
        reference_low=low,
        reference_high=high,
        reference_unit=normalized_unit(match["unit"]) if match["unit"] else fields["unit"],
    )
    fields["reference_status"] = reference_status(fields)


def _leading_unit(term: Term, text: str) -> tuple[str | None, str]:
    tail = text.lstrip(" :|,(")
    match = term.unit_pattern.match(tail)
    if not match:
        return None, text
    return normalized_unit(match[0]), tail[match.end() :].lstrip(" )|")


def reading_pattern(hit: Match, clause: str) -> re.Pattern:
    """Парный формат задаётся названием показателя, в том числе у повторов."""
    kind, name = hit.term.calculation, clause[hit.start : hit.end]
    if kind == "systolic" and name != "сад" and not name.startswith("систол"):
        return _PRESSURE
    if kind == "qt" and "/" in name:
        return _QT_PAIR
    return _VALUE


def observation(hit: Match, clause: str, text: str) -> dict | None:
    """Разобрать одну строку бланка или часть фразы после названия показателя."""
    term = hit.term
    kind = term.calculation
    if _PLAN.search(clause[: hit.start]) or _DISCARDED.search(clause):
        return None
    if kind == "ecg":
        return {"qualitative": True}
    if kind == "lab" and hit.start and clause[hit.start:hit.end] != term.label.casefold():
        prefix = clause[:hit.start].rstrip()
        # У показателя с уточнением нельзя терять само уточнение. Особенно
        # опасно переносить обозначение общего анализа на отдельную фракцию.
        if term.label.casefold().startswith("общий ") and re.search(r"\b(?:не)?пр(?:ям\w*)?\.?$", prefix):
            return None
    unit, text = _leading_unit(term, text)
    ref = None
    if (
        kind == "lab"
        and (before := _REFERENCE.match(text))
        and (before["bracket"] or (unit and before["low"] and text[before.end() :].strip(" |")))
    ):
        # Формат «Показатель Ед. изм. (Норма) Результат».
        ref = before
        text = text[ref.end() :].lstrip(" )]|")
    pattern = reading_pattern(hit, clause)
    value = pattern.match(text)
    if not value:
        return None
    fields = {}
    if pattern is _PRESSURE:
        fields.update(amount=int(value["high"]), diastolic=int(value["low"]))
    elif pattern is _QT_PAIR:
        fields.update(amount=parse_number(value["qt"]), qtc=parse_number(value["qtc"]))
    else:
        fields["amount"] = parse_number(value["value"])
        if value["cmp"]:
            fields["comparator"] = value["cmp"]
    tail = text[value.end() :]
    if re.match(r"[.,]?■", tail):
        # Цифры рядом с закрытым фрагментом могут быть только частью числа.
        return None
    if kind == "lab" and re.match(r"\s*\+", tail):
        # Градация вида «2+» не равна количественному результату 2.
        return None
    suffix = tail.lstrip(" |")
    enclosed = suffix.startswith("(") and term.unit_pattern.match(suffix, 1)
    if enclosed and re.match(r"\s*\)", suffix[enclosed.end():]):
        suffix = suffix[1:enclosed.end()] + suffix[suffix.index(")", enclosed.end()) + 1:]
    after = term.unit_pattern.match(suffix)
    if after:
        if unit and unit != normalized_unit(after[0]):
            return None
        unit = normalized_unit(after[0])
        tail = suffix[after.end() :]
    if re.match(r"\s*(?:/|[-–—]\s*\d|[.,]\d)", tail):
        return None
    if kind == "lab" and not unit and re.match(r"\s*\|\s*[%а-яa-zµμ]", tail):
        # В отдельной колонке напечатана единица другого показателя.
        return None
    if kind == "lab" and not ref:
        ref = _REFERENCE.match(tail)
    if (
        not unit
        and not ref
        and re.match(r"\s*(?!(?:и|повторно|при|от|на|в|за|с|по|был\w*)\b)[а-яa-z%µμ]", tail)
    ):
        return None
    if kind in {"systolic", "diastolic", "heart_rate", "pulse"}:
        if not unit:
            fields["unit_inferred"] = True
        unit = term.unit
    fields["unit"] = unit
    if ref:
        _add_reference(fields, ref)
    elif kind == "lab":
        fields["reference_status"] = "unknown"
    return fields


_HEADER = re.compile(r"^показатель[\s|]+ед\.?\s*изм\.?[\s|]+норма\b")
_DATE_COLUMN = re.compile(r"(\d{2}\.\d{2}\.\d{4})(?:\s*\d\d:\d\d)?")
_COLUMN = re.compile(rf"[<>≤≥]?\s*{_NUMBER}")


@dataclass(frozen=True)
class LabHeader:
    dates: list[str]
    start: int
    end: int


def lab_header(line: str, start: int) -> LabHeader | None:
    match = _HEADER.match(line)
    if not match:
        return None
    columns = line[match.end() :]
    dates = []
    if not _DATE_COLUMN.sub("", columns).strip(" \t|"):
        try:
            dates = [
                datetime.strptime(d, "%d.%m.%Y").date().isoformat() for d in _DATE_COLUMN.findall(columns)
            ]
        except ValueError:
            pass
    # При ошибке в заголовке не подменять дату анализа датой документа.
    return LabHeader(dates, start, start + len(line)) if columns.strip(" \t|") else None


def dated_lab_row(
    header: LabHeader,
    hits: list[Match],
    line: str,
    start: int,
    next_start: int,
    following: list[str],
    author: str,
) -> list[dict] | None:
    """Поддержать перенос столбца на следующую строку лишь при точном числе значений."""
    labs = [hit for hit in hits if hit.term.calculation == "lab"]
    if not labs or len({hit.term.code for hit in labs}) > 1:
        return None
    hit = labs[-1]
    if labs[0].start and line[: labs[0].start].strip(" |\t"):
        return None
    if re.search(r"\|[ \t]*\||\t *\t", line):
        # Пропуск нельзя заполнять из следующей строки или сдвигать вправо.
        return []
    unit, tail = _leading_unit(hit.term, line[hit.end :])
    ref = _REFERENCE.match(tail)
    if not ref:
        return None
    data = tail[ref.end() :].strip(" )]|\t")
    end = start + len(line)
    columns = [c for c in re.split(r"[\s|]+", data) if c]
    for extra in following:
        if len(columns) >= len(header.dates) or not _COLUMN.fullmatch(extra.strip()):
            break
        columns.append(extra.strip())
        end = next_start + len(extra.rstrip())
        next_start += len(extra)
    if len(columns) != len(header.dates) or not all(_COLUMN.fullmatch(c) for c in columns):
        return []
    rows = []
    for day, column in zip(header.dates, columns, strict=True):
        fields = {
            "fact_type": "measurement",
            "code": hit.term.code,
            "label": hit.term.label,
            "author": author,
            "date": day,
            "date_origin": "text",
            "precision": "day",
            "negated": False,
            "uncertain": False,
            "start": start,
            "end": end,
            "unit": unit,
            "amount": parse_number(column.lstrip("<>≤≥ ")),
            "evidence": [{"start": header.start, "end": header.end}, {"start": start, "end": end}],
        }
        if column[0] in "<>≤≥":
            fields["comparator"] = column[0]
        _add_reference(fields, ref)
        rows.append(fields)
    return rows


_STUDY = re.compile(
    r"\b(?P<ecg>экг|электрокардиограмм\w*)\b|\b(?:анализ\w*|биохимия|бланк\w*|лаборатор\w*)\b"
)
_RESET = re.compile(r"(?:^|[.!?;,]\s+)(?:у\s+(?:пациент\w*|меня)|(?:сам\s+)?пациент\w*|врач|осмотр|жалобы)\b")
_SPACES = re.compile(r"\s*")
_UNRESOLVED = re.compile(r"\b(?:его|ее|их|него|нее|них|чей|чья)\b|\[[^]]+\]")


@dataclass(frozen=True)
class StudyScope:
    skip: int = 0
    review: tuple[int, int] | None = None


def _unclear_heading(lead: str, heading: re.Match) -> bool:
    # Неизвестная подпись после названия исследования не доказывает принадлежность.
    title = lead.split(":", 1)[0]
    if _UNRESOLVED.search(title):
        return True
    suffix = title[heading.end() :].strip()
    return bool(re.fullmatch(r"[а-я]{3,48}", suffix) and not analyzer().word_is_known(suffix))


def separate_study(previous: str, current: str) -> bool:
    """Новый бланк после нумерованного заключения не наследует его объекты исследования."""
    title, separator, _ = current.partition(":")
    heading = _STUDY.match(title)
    if not separator or not heading or _unclear_heading(title, heading):
        return False
    if not re.search(r"№\s*[\d■]+", previous) or subject_of(title, "clinician", study=True) != "patient":
        return False
    # Одушевлённая форма множественного числа в результате исследования
    # сама по себе не называет владельца. Явную принадлежность не снимаем.
    found = False
    for word in re.findall(r"\b[а-я]{3,48}\b", previous):
        form = analyzer().parse(word)[0].tag
        if form.POS == "VERB":
            return False
        if person_cases(word):
            if form.number != "plur" or form.case != "nomn":
                return False
            found = True
    return found


def study_lines(text: str) -> list[str]:
    """Отделить начало исследования в середине строки без изменения ни одного смещения."""
    lines = []
    for line in text.splitlines(keepends=True):
        cursor = 0
        if _STUDY.search(line):
            for mark in boundaries(line):
                if mark[0].startswith(","):
                    continue
                start = mark.end()
                if _STUDY.match(line, _SPACES.match(line, start).end()):
                    lines.append(line[cursor:start])
                    cursor = start
        lines.append(line[cursor:])
    return lines


def study_scopes(lines: list[str]) -> dict[int, StudyScope]:
    """Один контекст для строк бланка, таблиц и дословных цитат модели."""
    scopes = {}
    blocked = False
    review = None
    heading_span = None
    offset = 0
    for index, raw in enumerate(lines):
        line = raw.strip()
        indent = len(raw) - len(raw.lstrip())
        start = offset + indent
        offset += len(raw)
        if not line:
            # После разрыва блока не выбрасываем возможные собственные результаты.
            # Без явной смены владельца они требуют ручной проверки.
            if blocked:
                blocked, review = False, heading_span
            continue
        lead = re.split(r"[.!?;]\s+", line, maxsplit=1)[0]
        heading = _STUDY.search(lead)
        if heading or line.endswith(":"):
            role, _ = speaker(lead)
            # Заголовок раздела с адресатом или исполнителем не называет
            # владельца лабораторного бланка. Владельца уточняем по самому заголовку.
            title = lead.split(":", 1)[0] if not heading else lead
            owner = subject_of(title, reported_author(title, role or "clinician"), study=bool(heading))
            if owner == "other" or (_DISCARDED.search(lead) and (line.endswith(":") or lead == line)):
                blocked, review = True, None
                heading_span = (start, start + len(lead))
            elif heading and (owner == "unclear" or _unclear_heading(lead, heading)):
                heading_span = (start, start + len(lead))
                blocked, review = False, heading_span
            elif _RESET.match(line) or re.search(r"\b(?:пациент\w*|моя|мои|мое)\b", lead):
                blocked, review = False, None
        elif _RESET.match(line):
            blocked, review = False, None
        if blocked:
            own = _RESET.search(line, 1)
            scopes[index] = StudyScope(skip=len(raw) if not own else indent + own.start() + 1)
            if own:
                blocked = False
        elif review:
            scopes[index] = StudyScope(review=review)
    return scopes


def invalid_observation(text: str) -> bool:
    """Отменённое измерение и пример бланка не подтверждают результат."""
    return bool(_DISCARDED.search(text))


_NEW_READING = re.compile(
    r"\b(?:повторн\w*|утром|вечером|днем|ночью|после\s+\w+|до\s+нагрузки|в\s+покое|"
    r"ранее|раньше|вчера|затем|позже|через\s+\w+|\d{1,2}:\d{2})\b"
)


@dataclass(frozen=True)
class Study:
    """Границы одного заключения и явная дата из его заголовка."""

    kind: str
    start: int
    end: int
    date: str | None
    author: str


def study_context(
    current: Study | None, clause: str, start: int, author: str, facts: list[dict], kinds: dict
) -> Study | None:
    heading = _STUDY.search(clause)
    inputs = [kinds.get(f.get("code")) for f in facts if kinds.get(f.get("code")) in {"heart_rate", "qt"}]
    if _NEW_READING.search(clause) or len(inputs) > len(set(inputs)):
        # Разные условия измерения нельзя объединять, даже если дата и документ совпадают.
        for fact in facts:
            if kinds.get(fact.get("code")) in {"heart_rate", "qt"}:
                fact["ambiguous_pair"] = True
        current = None
    if heading:
        dates = [
            d
            for d in find_time_mentions(mask_decimal_intervals(clause), None)
            if d.precision == "day" and d.value
        ]
        day = dates[0].value.isoformat() if len(dates) == 1 else None
        current = Study("ecg" if heading["ecg"] else "lab", start, start + len(clause), day, author)
    if not current or current.author != author:
        return None
    allowed = {"ecg", "qt", "qtc", "heart_rate"} if current.kind == "ecg" else {"lab"}
    related = [f for f in facts if kinds.get(f.get("code")) in allowed]
    if (
        not heading
        and not related
        and not re.match(r"^(?:показатель|референс|результат|ед\.?\s*изм)", clause)
    ):
        return None
    for fact in related:
        if current.kind == "ecg":
            fact["ecg_block"] = current.start
        if (
            current.start < start
            and fact.get("date_origin") != "text"
            and (current.date or current.kind == "ecg")
        ):
            if current.date:
                fact.update(date=current.date, date_origin="text", precision="day")
            fact["evidence"] = [
                {"start": current.start, "end": current.end},
                *(fact.get("evidence") or [{"start": fact["start"], "end": fact["end"]}]),
            ]
    return current


def bazett_results(facts: list[dict], terms: dict[str, Term]) -> list[dict]:
    """Не связывать разные исследования при нескольких возможных парах."""
    groups = defaultdict(list)
    qt, rate, target = terms["qt"], terms["heart_rate"], terms["bazett"]
    for item in facts:
        if (
            item.get("code") not in {qt.code, rate.code}
            or item.get("fact_type") != "measurement"
            or item.get("subject", "patient") != "patient"
            or item.get("precision") not in {"day", "unknown"}
            or any(
                item.get(k)
                for k in (
                    "negated",
                    "uncertain",
                    "review_reason",
                    "comparator",
                    "derived",
                    "missing",
                    "date_approximate",
                    "end_date",
                    "ambiguous_pair",
                )
            )
        ):
            continue
        # За пределами явного блока связываем лишь показатели из одной фразы.
        group = (
            ("block", item["ecg_block"]) if "ecg_block" in item else ("clause", item["start"], item["end"])
        )
        groups[(group, item.get("date"), item.get("author"))].append(item)
    results = []
    for entries in groups.values():
        if len(entries) != 2 or entries[0]["code"] == entries[1]["code"]:
            continue
        interval, pulse = sorted(entries, key=lambda item: item["code"] != qt.code)
        if "ecg_block" not in interval and abs(interval["start"] - pulse["start"]) > 180:
            continue
        if interval.get("unit") not in {"с", "мс"} or pulse.get("unit") != rate.unit:
            continue
        amounts = (interval.get("amount"), pulse.get("amount"))
        if not all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in amounts):
            continue
        qt_ms = interval["amount"] * (1000 if interval["unit"] == "с" else 1)
        heart_rate = pulse["amount"]
        corrected = qt_ms * math.sqrt(heart_rate / 60)
        if not math.isfinite(corrected):
            continue
        spans = sorted(
            {(span["start"], span["end"]) for item in entries for span in item.get("evidence") or [item]}
        )
        results.append(
            {
                **{
                    key: interval[key]
                    for key in ("fragment_id", "author", "date", "date_origin", "precision")
                    if key in interval
                },
                "start": spans[0][0],
                "end": max(end for _, end in spans),
                "evidence": [{"start": start, "end": end} for start, end in spans],
                "fact_type": "measurement",
                "code": target.code,
                "label": target.label,
                "amount": round(corrected),
                "unit": target.unit,
                "qt_ms": qt_ms,
                "heart_rate": heart_rate,
                "input_corrected": any(e.get("input_corrected") for e in entries),
                "derived": True,
                "calculation": "bazett",
                "negated": False,
                "uncertain": False,
            }
        )
    return results
