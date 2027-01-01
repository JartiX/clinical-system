"""Числовые наблюдения и сравнение с границами, указанными в самом документе."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ..morphology import analyzer
from .dates import parse_number

if TYPE_CHECKING:
    from .catalog import Term
    from .term_matching import Match


_NUMBER = r"\d{1,7}(?:[.,]\d{1,7})?"
_SEPARATOR = r"[\s:=|—–]*(?:-\s+)?"
_DECIMAL_INTERVAL = re.compile(r"(?<![\d.])\d+\.\d+\s*[-–—−]\s*\d+\.\d+(?![\d.])")
_CHANGE = r"(?:повы[шс]|(?:по|с)ни[жз]|увелич|уменьш|(?:вы|воз)рос|подня|упал|подъем|рост|падени|учащ)\w*"
_COMPARISON = r"<=|>=|[<>≤≥]|не\s+(?:выше|ниже|более|менее|больше|меньше)|(?:менее|более|ниже|выше|больше|меньше)\b"
_LIMIT = rf"(?:(?P<change>{_CHANGE})\s+(?=до\s+))?(?P<parenthesis>\(\s*(?=до\s+|{_COMPARISON}))?(?P<limit>до\s+)?"
_VALUE = re.compile(
    rf"{_SEPARATOR}(?:(?:состав(?:ил\w*|ляет)|был[аио]?)\s+|(?:повышен|понижен|снижен)\w*\s+(?!до\b))?"
    rf"{_LIMIT}(?P<cmp>{_COMPARISON})?\s*(?P<value>{_NUMBER})(?!\d|[.,]\d)"
)
_PRESSURE = re.compile(
    rf"{_SEPARATOR}(?:(?:вечером|утром|было|составило|справа|слева)\s+)?{_LIMIT}"
    rf"(?P<cmp>{_COMPARISON})?\s*(?P<high>\d{{2,3}})\s*(?:[/\\]|на)\s*(?P<low>\d{{2,3}})(?!\d|[.,/]\d)"
)
_QT_PAIR = re.compile(rf"{_SEPARATOR}(?P<qt>{_NUMBER})\s*/\s*(?P<qtc>{_NUMBER})(?!\d|[.,/]\d)")
NON_BLOOD_MATERIAL = (
    r"моч[аиуе]|ликвор\w*|мокрот\w*|кал(?:а|е)?|слюн\w*|мазок|мазк\w*|"
    r"спинномозгов\w*\s+жидкост\w*"
)
_DISCARDED = re.compile(
    r"\b(?:недостоверн\w*|аннулирован\w*|ошибочн\w*|неверн\w*|опечатк\w*|"
    rf"образец(?!\s+(?:крови|сыворотки|плазмы|{NON_BLOOD_MATERIAL})\b)|пример\s+заполнения|"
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


def normalized_comparator(text: str) -> str:
    return {
        "<=": "≤", ">=": "≥", "менее": "<", "ниже": "<", "меньше": "<",
        "более": ">", "выше": ">", "больше": ">",
        "не выше": "≤", "не более": "≤", "не больше": "≤",
        "не ниже": "≥", "не менее": "≥", "не меньше": "≥",
    }.get(" ".join(text.split()), text)


def specimen_name(text: str) -> str:
    if " " in text:
        return text
    return next((word.normal_form for word in analyzer().parse(text) if word.tag.POS == "NOUN"), text)


def mark_specimen(fields: dict, label: str, specimen: str) -> None:
    """Без отдельного термина сохраняем материал в названии и оставляем код пустым."""
    fields.update(specimen=specimen, label=f"{label} ({specimen})", code=None)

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


def apply_comparison(fields: dict, prefix: str, value: re.Match) -> None:
    """Отличать верхний предел от значения, достигнутого в результате изменения."""
    if comparison := value.groupdict().get("cmp"):
        fields["comparator"] = normalized_comparator(comparison)
        return
    if not value.groupdict().get("limit") or value["change"]:
        return
    if value["parenthesis"]:
        fields["comparator"] = "≤"
        return
    before = re.split(r"[,;:!?\n]", prefix)[-1].strip()
    if re.search(rf"\b{_CHANGE}\s*$", before):
        return
    if not before or re.fullmatch(r"у\s+(?:пациент\w*|меня)", before) or all(
        analyzer().parse(word)[0].tag.POS == "ADVB" for word in before.split()
    ):
        fields["comparator"] = "≤"
    else:
        # Значение в такой фразе точно не следует использовать как точное.
        fields.update(comparator="≤", review_reason="meaning", quality_issue="meaning")


_NUMBER_TRAILER = re.compile(
    r"[.,]?\s*(?:■|…|\.{2,})|\s*[-−–—]\s*(?:\d|■)|:\d|\s+(?:или|либо)\s+\d"
)


def incomplete_reading(tail: str) -> bool:
    """Замаскированная часть, разорванный диапазон или дробь не дают точного числа."""
    return bool(_NUMBER_TRAILER.match(tail) or re.match(r"[.,]\d", tail))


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
    apply_comparison(fields, clause[:hit.start], value)
    tail = text[value.end() :]
    if incomplete_reading(tail):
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
    if after and re.match(r"\s*(?:/|[-–—]\s*\d|[.,]\d|(?:или|либо)\s+\d)", tail):
        return None
    if kind == "lab" and not unit and re.match(r"\s*\|\s*[%а-яa-zµμ]", tail):
        # В отдельной колонке напечатана единица другого показателя.
        return None
    if kind == "lab" and not ref:
        ref = _REFERENCE.match(tail)
    if not ref and not after and re.match(r"\s*(?:\d|[/×*^]|[хx]\s*10)", tail):
        return None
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
_COLUMN = re.compile(rf"(?P<cmp><=|>=|[<>≤≥])?\s*(?P<value>{_NUMBER})")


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
    data = re.sub(r"([<>]=?|[≤≥])\s+(?=\d)", r"\1", data)
    columns = [c for c in re.split(r"[\s|]+", data) if c]
    for extra in following:
        if len(columns) >= len(header.dates) or not _COLUMN.fullmatch(extra.strip()):
            break
        columns.append(extra.strip())
        end = next_start + len(extra.rstrip())
        next_start += len(extra)
    readings = [_COLUMN.fullmatch(c) for c in columns]
    if len(readings) != len(header.dates) or not all(readings):
        return []
    rows = []
    for day, reading in zip(header.dates, readings, strict=True):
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
            "amount": parse_number(reading["value"]),
            "evidence": [{"start": header.start, "end": header.end}, {"start": start, "end": end}],
        }
        if reading["cmp"]:
            fields["comparator"] = normalized_comparator(reading["cmp"])
        _add_reference(fields, ref)
        rows.append(fields)
    return rows


def invalid_observation(text: str) -> bool:
    """Отменённое измерение и пример бланка не подтверждают результат."""
    return bool(_DISCARDED.search(text))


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
