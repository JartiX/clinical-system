"""Контекст назначения, его продолжение и календарные опоры одной фразы."""

import re
from dataclasses import dataclass
from datetime import date

from .catalog import Term
from .dates import TimeMention, find_time_mentions
from .dosage import _DOSE_RE, _PREVIOUS_DOSE, exclude_dose_schedules
from .language import language
from .measurements import mask_decimal_intervals
from .medication_actions import Action, _actions, _list_heading, _med_list
from .term_matching import Match

_SEQUENCE = re.compile(r"^\s*(?:а\s+)?(?:потом|затем|теперь|через|спустя|впоследствии)\b")
_FORWARD = re.compile(r"\b(?:через|спустя)\s+")


@dataclass(frozen=True)
class ClauseContext:
    meds: list[Match]
    actions: list[Action]
    continuation: dict | None
    times: list[TimeMention]
    date_source: dict | None
    intent: str | None


def _regimen(clause: str, hits: list[Match], previous: list[dict], author: str):
    """Продолжение схемы без названия допустимо только при однозначном предшественнике."""
    meds = [hit for hit in hits if hit.term.fact_type == "medication"]
    actions = _actions(clause, meds)
    previous_meds = [fact for fact in previous if fact["fact_type"] == "medication"]
    has_titration = any(action.action == "change" for action in actions)
    sequence = _SEQUENCE.match(clause)
    has_transition = sequence and any(action.action in {"start", "change", "stop"} for action in actions)
    resumed_intake = any(a.action in {"taking", "not_taking"} for a in actions) and (
        _DOSE_RE.search(clause) or any(a.action == "not_taking" for a in actions)
    )
    if (
        not meds
        and len(previous_meds) == 1
        and previous_meds[0]["author"] == author
        and not previous_meds[0]["negated"]
        and not previous_meds[0]["uncertain"]
        and not previous_meds[0].get("review_reason")
        and (has_transition or resumed_intake or (has_titration or sequence) and _DOSE_RE.search(clause))
    ):
        term = previous_meds[0]
        meds = [Match(Term("medication", term["code"], term["label"]), 0, 0)]
        if not actions:
            actions = [Action("change", term["intent"], 0, 0)]
        return meds, actions, term, has_titration
    return meds, actions, None, has_titration


def _calendar(clause, hits, previous, author, anchor, meds, actions, has_titration):
    rules = language()
    future_plan = any(
        action.intent == "prescription" and clause[action.start : action.end].split(" ", 1)[0].endswith("ть")
        for action in actions
    )
    if (
        any(action.intent == "prescription" for action in actions)
        and re.search(r"\b(?:до|по)\s+\d", clause)
        and not re.search(r"\b(?:с|от)\s+", clause)
        and not rules["history"].search(clause)
    ):
        future_plan = True
    time_sources = {
        fact["date"]: fact
        for fact in previous
        if fact.get("date")
        and fact["precision"] == "day"
        and fact.get("date_origin") == "text"
        and fact["author"] == author
        and not fact.get("negated")
        and not fact.get("uncertain")
        and not fact.get("review_reason")
    }
    previous_source = (
        next(iter(time_sources.values())) if len(time_sources) == 1 and _FORWARD.search(clause) else None
    )
    narrative_anchor = date.fromisoformat(previous_source["date"]) if previous_source else None
    date_text = mask_decimal_intervals(clause) if any(h.term.calculation == "lab" for h in hits) else clause
    times = find_time_mentions(
        date_text, anchor, prefer_future=future_plan, narrative_anchor=narrative_anchor
    )
    if meds:
        times = exclude_dose_schedules(clause, times)
    if meds and has_titration:
        # В записи «с 1.25 до 2.5 мг» первая дробь похожа на дату без года.
        for dose in _DOSE_RE.finditer(clause):
            if old := _PREVIOUS_DOSE.search(clause[: dose.start()]):
                times = [t for t in times if not (old.start("old") <= t.start < old.end("old"))]
    return times, previous_source


def _intent(clause: str, meds: list[Match], context: str | None) -> str | None:
    rules = language()
    if (
        meds
        and context
        and not (
            context == "reply"
            or meds[0].start == 0
            or _med_list(clause[: meds[0].start])
            or _list_heading(clause[:meds[0].start])
            or rules["prescription_heading"].match(clause)
            or rules["taken_heading"].match(clause)
        )
    ):
        context = None
    if context == "reply":
        context = "actual"
    return context


def resolve_context(
    clause: str, hits: list[Match], previous: list[dict], author: str, anchor: date | None, context: str | None,
) -> ClauseContext:
    meds, actions, continuation, has_titration = _regimen(clause, hits, previous, author)
    times, date_source = _calendar(clause, hits, previous, author, anchor, meds, actions, has_titration)
    return ClauseContext(meds, actions, continuation, times, date_source, _intent(clause, meds, context))
