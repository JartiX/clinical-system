"""Привязка дат и интервалов к конкретному событию в предложении."""

import re
from datetime import date

from .dates import TimeMention
from .event_intent import historical_event, masked_event_date
from .language import has_predicate, temporal_boundary
from .medication_actions import Action
from .term_matching import Match, _distance, _matches

_RANGE_START = re.compile(r"\b(?:с|от|начиная\s+с)\s*$")
_RANGE_END = re.compile(r"\s*(?:по|до|[-–—])\s*")


def _event_times(clause: str, hit: Match, times: list[TimeMention]) -> list[TimeMention]:
    """Не переносить дату другого сказуемого и год документа вместо скрытого года."""
    result = []
    for i, t in enumerate(times):
        boundary = t.end
        if i + 1 < len(times) and _RANGE_END.fullmatch(clause[t.end:times[i + 1].start]):
            boundary = times[i + 1].end
        if t.precision == "month" and re.match(r"\s*■", clause[boundary:]) and not re.search(
            r"\d{4}", clause[t.start:boundary]
        ):
            continue
        follows = t.start >= hit.end
        gap = clause[hit.end:t.start] if follows else clause[t.end:hit.start]
        if "," in gap:
            adjacent = gap.rsplit(",", 1)[-1] if follows else gap.split(",", 1)[0]
            if has_predicate(adjacent) or any(other.term.fact_type == "event" for other in _matches(gap)):
                continue
        result.append(t)
    return result


def _date_fields(
    clause: str,
    times: list[TimeMention],
    anchor: date | None,
    hit: Match,
    action: Action | None,
    ambiguous_context: bool,
) -> dict:
    if boundary := temporal_boundary(clause, hit.start):
        times = [mention for mention in times if mention.start >= boundary]
        ambiguous_context = True
    if hit.term.fact_type == "event":
        local = _event_times(clause, hit, times)
        ambiguous_context |= (
            len(local) != len(times) or historical_event(clause[:hit.start])
            or masked_event_date(clause[:hit.start], clause[hit.end:])
        )
        times = local
    if hit.term.fact_type == "diagnosis":
        times = [
            t for t in times if not (t.start >= hit.end and (
                has_predicate(clause[hit.end:t.start]) or ":" in clause[hit.end:t.start]
            ))
            and not (t.end <= hit.start and has_predicate(clause[t.end:hit.start]) and "," in clause[t.end:hit.start])
        ]
    # Две даты интервала относятся к одному утверждению.
    ranges = {
        i: times[i + 1]
        for i, mention in enumerate(times[:-1])
        if (
            _RANGE_START.search(clause[: mention.start])
            or hit.term.fact_type == "event"
            and re.fullmatch(r"\s*[-–—]\s*", clause[mention.end:times[i + 1].start])
            and not clause[hit.end:mention.start].strip(" :(")
            and mention.start >= hit.end
        )
        and _RANGE_END.fullmatch(clause[mention.end : times[i + 1].start])
    }
    range_ends = {end.start for end in ranges.values()}
    candidates = [(i, mention) for i, mention in enumerate(times) if mention.start not in range_ends]
    if candidates:
        left = min(hit.start, action.start) if action else hit.start
        right = max(hit.end, action.end) if action else hit.end
        i, first = min(candidates, key=lambda pair: _distance(pair[1].start, pair[1].end, left, right))
        end = ranges.get(i)
        if end and (not first.value or not end.value or first.value > end.value):
            return {"date": None, "precision": "unknown", "date_origin": "text"}
        if (
            hit.term.fact_type == "medication"
            and action
            and action.action in {"prescribed", "taking", "start", "change"}
            and re.search(r"\b(?:до|по)\s*$", clause[: first.start])
        ):
            start = (
                anchor if anchor and first.value and anchor <= first.value and not ambiguous_context else None
            )
            return {
                "date": start.isoformat() if start else None,
                "precision": "day" if start else "unknown",
                "date_origin": "document" if start else "unknown",
                "end_date": first.value.isoformat() if first.value else None,
                "end_precision": first.precision,
            }
        fields = {
            "date": first.value.isoformat() if first.value else None,
            "precision": first.precision,
            "date_origin": "text",
        }
        if first.approximate:
            fields["date_approximate"] = True
        if end and end.value and (not first.value or first.value <= end.value):
            fields["end_date"] = end.value.isoformat()
            fields["end_precision"] = end.precision
        if _RANGE_START.search(clause[: first.start]):
            fields["since"] = True
        return fields
    if not anchor or ambiguous_context:
        return {"date": None, "precision": "unknown", "date_origin": "unknown"}
    return {"date": anchor.isoformat(), "precision": "day", "date_origin": "document"}
