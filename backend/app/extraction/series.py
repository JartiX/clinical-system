"""Выделение последовательных числовых результатов одного показателя."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .dates import find_time_mentions
from .measurement_values import _RELATIVE_TIME
from .measurements import invalid_observation, reading_pattern

if TYPE_CHECKING:
    from .term_matching import Match


_REPEAT = r"повторно(?:\s*[:=]\s*|\s+)"
_JOIN = re.compile(
    rf"(?:(?:\s*,\s+|\s+и\s+)(?:{_REPEAT})?(?:{_RELATIVE_TIME.pattern}\s*[:=]?\s+)?|\s+{_REPEAT})(?=\d)"
)
_END = re.compile(r"\s*[.!?]?\s*$")
_NEXT_TERM = re.compile(r"\s*(?:,\s*|\sи\s+)?$")


def _reading_end(hit: Match, part: str, start: int, pattern: re.Pattern) -> int | None:
    value = pattern.match(part, start)
    if not value or value.groupdict().get("cmp"):
        return None
    end = value.end()
    unit_pattern = hit.term.unit_pattern
    unit = unit_pattern.match(part, end) if unit_pattern else None
    if unit:
        end = unit.end()
        if (
            hit.term.calculation in {"systolic", "diastolic"}
            and unit[0].endswith("ст")
            and part[end : end + 1] == "."
        ):
            end += 1
    elif find_time_mentions(value[0].strip(), None):
        return None
    return end


def split_series(clause: str, hits: list[Match]) -> list[tuple[int, int, int]]:
    """Вернуть начало названия и границы каждого повтора в нормализованной фразе."""
    if not any(h.term.fact_type == "measurement" for h in hits) or invalid_observation(clause):
        return []
    results = []
    for index, hit in enumerate(hits):
        kind = hit.term.calculation
        if hit.term.fact_type != "measurement" or not kind or kind == "ecg":
            continue
        pattern = reading_pattern(hit, clause)
        has_next_term = index + 1 < len(hits)
        right = hits[index + 1].start if has_next_term else len(clause)
        part = clause[hit.end : right]
        first = 1 if kind == "heart_rate" and part.startswith(".") else 0
        first_end = _reading_end(hit, part, first, pattern)
        separator = _JOIN.match(part, first_end) if first_end is not None else None
        while separator:
            start = separator.end()
            end = _reading_end(hit, part, start, pattern)
            if end is None:
                break
            separator = _JOIN.match(part, end)
            if not (
                separator or _END.fullmatch(part, end) or (has_next_term and _NEXT_TERM.fullmatch(part, end))
            ):
                break
            results.append((hit.start, hit.end + start, hit.end + end))
    return results
