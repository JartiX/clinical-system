"""Проверка действия, дозы и принадлежности назначения в предложении модели."""

import re
from itertools import pairwise

from ..facts.medication import FREQUENCY as _FREQUENCY
from ..morphology import analyzer
from .dosage import _DOSE_RE, _dose
from .intake_period import supported_period
from .language import language as _language
from .language import speaker
from .medication_actions import _actions, _medication_fields
from .model_context import supported_action
from .negation import _LIST, _negated
from .term_matching import _fold


def _literal_medication(fields, text, literal, matches, dates, *, prescribed):
    """Проверить связь действия и дозы именно с найденным названием препарата."""
    meds = [hit for hit in matches if hit.term.fact_type == "medication"]
    actions = _actions(text, meds)
    if _language()["allergy_context"].search(text):
        raise ValueError()
    local, action = _medication_fields(
        text,
        literal,
        meds,
        actions,
        fields.author,
        _negated(text, meds, meds.index(literal)),
        "prescription" if prescribed else None,
        dates,
    )
    if fields.action not in {None, "mention"} and (
        (action is None and not prescribed)
        or fields.action != local["action"]
        or (fields.intent and fields.intent != local["intent"])
    ):
        raise ValueError()
    if fields.negated != local["negated"]:
        raise ValueError()
    shared = (
        action
        and len(meds) > 1
        and len(actions) == 1
        and (action.end <= meds[0].start or action.start >= meds[-1].end)
        and fields.action not in {None, "mention"}
    )
    if shared:
        # Общее действие допустимо для перечисления, но не для выбора или другого сказуемого.
        between = [_DOSE_RE.sub(" ", text[left.end : right.start]) for left, right in pairwise(meds)]
        if any(not _LIST.fullmatch(part) or re.search(r"\b(?:или|либо)\b", part) for part in between):
            raise ValueError()
        tail = text[max(meds[-1].end, action.end) :]
        if any(analyzer().parse(word)[0].tag.POS in {"VERB", "INFN"} for word in re.findall(r"[а-я]+", tail)):
            raise ValueError()
    return local, bool(shared)


def check_action(fields, quote, assertion, scope, action_evidence):
    kind = fields.fact_type
    text = _fold(quote)
    if action_evidence is not None:
        if not (
            kind == "medication"
            and scope
            and fields.action in {"taking", "not_taking", "stop", "start", "change"}
            and fields.intent in {None, "actual"}
            and isinstance(action_evidence, str)
            and 2 <= len(action_evidence) <= 140
            and quote.count(action_evidence) == 1
        ):
            raise ValueError()
        if (assertion and _fold(action_evidence) not in assertion.text) or not re.search(
            r"(?<!\w)" + re.escape(action_evidence) + r"(?!\w)", quote
        ):
            raise ValueError()
        if not supported_action(fields.action, action_evidence, assertion.text if assertion else text):
            raise ValueError()


def check_regimen(fields, text, related, terms, assertion, frequency, *, prescribed=False):
    if (
        not prescribed and (fields.intent == "prescription" or fields.action == "prescribed")
        and not any(item.get("intent") == "prescription" for item in related)
        and not any(action.intent == "prescription" for action in _actions(text))
    ):
        raise ValueError()
    fields.action = fields.action or "mention"
    intent = {
        "taking": "actual",
        "not_taking": "actual",
        "prescribed": "prescription",
        "mention": "mention",
    }
    if fields.action in intent:
        if fields.intent and fields.intent != intent[fields.action]:
            raise ValueError()
        fields.intent = intent[fields.action]
    elif fields.intent not in {"actual", "prescription"}:
        raise ValueError()
    if fields.action == "not_taking":
        fields.negated = True
    if fields.action == "taking" and fields.negated:
        raise ValueError()
    if fields.action != "mention" and not assertion and not prescribed:
        # Перечень препаратов и доз сам по себе не доказывает назначения или приёма.
        remainder = text
        for term in reversed(terms):
            remainder = remainder[: term.start] + " " + remainder[term.end :]
        for item in related:
            if dose_text := item.get("dose_text"):
                remainder = remainder.replace(_fold(dose_text), " ")
        _, remainder = speaker(remainder)
        if isinstance(frequency, str):
            remainder = remainder.replace(_fold(frequency), " ")
        remainder = _FREQUENCY.sub(" ", remainder)
        if not re.search(r"[а-яa-z]{3,}", remainder):
            raise ValueError()


def dosage_fields(fields, text, terms, literal, dates, assertion, *, prescribed=False):
    details = {}
    literal_medication, shared_action = (
        _literal_medication(fields, text, literal, terms, dates, prescribed=prescribed)
        if literal and fields.fact_type == "medication" and not assertion
        else (None, False)
    )
    if fields.action in {"taking", "not_taking"}:
        period = literal_medication.get("intake_period") if literal_medication else supported_period(
            text, fields.action, _actions(text)
        )
        if fields.intake_period and fields.intake_period != period:
            details.update(review_reason="meaning", quality_issue="action")
        # Утверждение модели о времени само по себе не подтверждает текущего приёма.
        fields.intake_period = period
    if fields.dose is not None:
        dosage = literal_medication if literal_medication is not None else _dose(text, 0, len(text), dates)
        if not dosage.get("dose") or _fold(fields.dose) not in {dosage.get("dose_text"), dosage.get("strength")}:
            raise ValueError()
        if assertion and len(list(_DOSE_RE.finditer(text))) != 1:
            raise ValueError()
        fields.dose = dosage["dose"]
        details.update({key: dosage[key] for key in ("dose", "dose_text", "prior_dose", "strength") if key in dosage})
    return details, shared_action
