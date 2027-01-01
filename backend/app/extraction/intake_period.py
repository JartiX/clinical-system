"""Время фактического приёма в одной позиции. Пропущенная дата не означает «сейчас»."""

import re
from functools import lru_cache

from ..morphology import analyzer
from .language import language

_INTAKE = {"taking", "not_taking"}


@lru_cache(maxsize=256)
def _tense(verb: str) -> str | None:
    """Среди разборов слова действия учитываем только личные формы глагола."""
    forms = [p.tag for p in analyzer().parse(verb) if p.tag.POS == "VERB"]
    if not forms:
        return None
    if all(t.tense == "past" and t.aspect == "impf" for t in forms):
        return "past"
    if all(t.tense == "pres" for t in forms):
        return "current"
    return None


def action_period(clause: str, marker) -> str | None:
    if not marker or marker.action not in _INTAKE or marker.intent != "actual":
        return None
    # Рассматриваем именно найденный глагол, а не все события в предложении.
    words = re.findall(r"[а-я]+", clause[marker.start:marker.end])
    tenses = {tense for word in words if (tense := _tense(word))}
    if len(tenses) != 1:
        return None
    tense = tenses.pop()
    left = max(clause.rfind(sign, 0, marker.start) for sign in ",;.!?\n") + 1
    if tense == "current" and language()["history"].search(clause[left:marker.start]):
        return None
    return tense


def supported_period(text: str, action: str, markers) -> str | None:
    """Несогласованные периоды нельзя переносить между разными действиями."""
    values = {action_period(text, marker) for marker in markers if marker.action == action}
    return values.pop() if len(values) == 1 else None


def distinct_periods(first, second):
    return bool(first.get("intake_period") and second.get("intake_period")
                and first["intake_period"] != second["intake_period"])
