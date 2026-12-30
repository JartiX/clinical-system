"""Отличие состоявшегося события от плана, упоминания и результата."""

import re

from ..morphology import analyzer
from .dates import TimeMention
from .language import has_predicate
from .medication_actions import Action
from .term_matching import Match


def _referral(prefix: str) -> bool:
    """Направление с зависимым инфинитивом не подтверждает посещение."""
    words = re.findall(r"\b[а-я]+\b", prefix)
    if not words or analyzer().parse(words[-1])[0].tag.POS != "INFN":
        return False
    for word in reversed(words[:-1]):
        forms = analyzer().parse(word)
        if any(f.normal_form == "направить" for f in forms):
            return True
        if forms[0].tag.POS in {"VERB", "PRTS"}:
            break
    return False


def _event_fields(
    clause: str, hit: Match, context: str | None, actions: list[Action],
    author: str, times: list[TimeMention], negated: bool, check_denial: bool,
    facts: list[dict], quote_start: int, end: int,
) -> dict | None:
    """Различить упоминание, направление, результат и совершившееся событие."""
    term = hit.term
    fields = {"negated": negated}
    # Раздел плана, направление и список процедур не подтверждают проведения.
    before, after = clause[:hit.start], clause[hit.end:]
    outcome = re.search(r"\b(?:исход|итог|результат|заключение)\w*\s+$", before)
    if outcome and len(re.findall(r"[-–—]\s*\d+\b", after)) > 1:
        # Бланк с несколькими альтернативами не подтверждает выбор одной из них.
        return None
    if outcome:
        # В одной строке формы бывает несколько полей с названием
        # события. Цитата у них общая, второго утверждения нет.
        if any(
            entry["code"] == term.code and entry["start"] == quote_start and entry["end"] == end
            and entry.get("intent") in {None, "mention"} and entry["negated"] == negated
            for entry in facts
        ):
            return None
        fields.update(review_reason="meaning", quality_issue="action", _outcome=True)
        if term.code == "consultation":
            fields["intent"] = "mention"
    elif check_denial and not negated and re.search(r"\bбез\s+$", before):
        fields.update(intent="mention", review_reason="meaning", quality_issue="denial")
    elif re.search(r"\b(?:до|после)\s+(?:\w+\s+)?$", before):
        fields.update(intent="mention", review_reason="meaning", quality_issue="action")
    elif (
        context == "prescription"
        or re.search(r"\b(?:направлен[аоы]?|направление|направля\w*|показания)\s+на\s+$", before)
        or _referral(before)
        or any(item.intent == "prescription" for item in actions)
    ):
        fields.update(intent="prescription", review_reason="meaning", quality_issue="action")
    elif (
        clause.endswith(":")
        or not actions and not negated and (
            re.search(r"\bна\s+$", clause[:hit.start]) and not has_predicate(clause[:hit.start].rsplit(",", 1)[-1])
            or author == "clinician" and not times and not has_predicate(clause)
        )
    ):
        fields.update(intent="mention", review_reason="meaning", quality_issue="action")
    elif actions:
        fields["intent"] = "actual"
    return fields
