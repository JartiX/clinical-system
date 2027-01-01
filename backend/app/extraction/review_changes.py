"""Предложения к конкретной записи. Неподтверждённые значения не меняют исходный факт."""

import re
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from ..facts.schema import corrected_value
from .dates import find_time_mentions
from .dosage import _dose
from .medication_actions import _actions, entry_bounds
from .model_context import quoted_frequency
from .review_support import verify_changes
from .subject_context import patient_subject_supported
from .term_matching import _fold, _matches

Advice = Literal["question", "condition", "heading", "example", "normal", "unrelated", "unsupported"]
Author = Literal["patient", "clinician", "informant", "unknown"]
Subject = Literal["other", "patient", "unclear"]
Intent = Literal["actual", "mention", "prescription"]
Action = Literal["prescribed", "taking", "not_taking", "mention", "start", "change", "stop"]


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    i: int = Field(ge=0)
    issue: Literal["meaning", "subject", "condition", "denial", "incomplete", "action", "author", "dose", "date"]
    person: Subject | None = Field(default=None, validation_alias=AliasChoices("subject", "person"))
    advice: Advice | None = None
    author: Author | None = None
    negated: bool | None = None
    uncertain: bool | None = None
    literal: str | None = Field(
        default=None, min_length=3, max_length=120, validation_alias=AliasChoices("literal", "label")
    )
    intent: Intent | None = None
    action: Action | None = None
    intake_period: Literal["past", "current"] | None = None
    basis: str | None = Field(default=None, min_length=2, max_length=160)
    dose: str | None = Field(default=None, min_length=1, max_length=128)
    frequency: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def normalize_fields(cls, raw):
        """Принимаем обозначения из первого прохода без смешивания противоречивых ответов."""
        if not isinstance(raw, dict):
            return raw
        data = raw.copy()
        if data.get("issue") == "incomplete" and data.get("advice") == "incomplete":
            data.pop("advice")
        if data.get("issue") == "dose" and isinstance(data.get("dose"), str) and len(data["dose"]) > 128:
            # Длинная схема не поместится в поле дозы. Оставляем вопрос ко всей цитате.
            data.pop("dose")
        if data.get("issue") == "date" and isinstance(data.get("date"), str):
            # Свободная дата из ответа не заменяет календарную привязку к источнику.
            data.pop("date")
        if "subject" in data and data.get("subject") == data.get("person"):
            data.pop("person", None)
        if "literal" in data and data.get("literal") == data.get("label"):
            data.pop("label", None)
        if data.get("issue") == "intent" and data.get("intent") is not None:
            data["issue"] = "action"
        if "issue" not in data and data.get("advice"):
            data["issue"] = {"unrelated": "subject", "condition": "condition"}.get(data["advice"], "meaning")
        if data.get("issue") == "advice" and data.get("advice"):
            data["issue"] = "meaning"
        return data


def _check_subject(doc, item, note):
    original = item.get("model_subject")
    if note.person == "patient" and doc and patient_subject_supported(doc, item):
        item.update(review_reason="meaning", subject="patient", model_subject="patient")
        if item.get("quality_issue") == "subject":
            item.pop("quality_issue")
        return
    other = note.person == "other" or item.get("subject") == "other"
    item.update(
        review_reason="subject", subject="other" if other else "unclear",
        model_subject=note.person or original or "unclear",
    )
    item.pop("alias_candidate", None)


def _literal(phrase, quote, original):
    """Не заменять названием реплику целиком и не принимать обрезанное слово."""
    return bool(
        phrase and phrase.strip() == phrase and quote.count(phrase) == 1
        and not re.search(r"[■\d\n@?!;:]", phrase) and 2 <= len(phrase.split()) <= 10
        and _fold(phrase) != _fold(quote.strip(" .\r\n"))
        and (_fold(original) in _fold(phrase) or _fold(phrase) in _fold(original))
        and re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", quote)
    )


def _attributes(item, note, quote):
    kind = item["fact_type"]
    changes = {}
    if note.issue in {"author", "subject"} and note.author not in {None, "unknown"}:
        changes["author"] = note.author
    if note.uncertain:
        changes["uncertain"] = True
    if (
        kind == "event" and note.issue == "action" and note.intent
        and not (item.get("intent") == "prescription" and note.intent == "mention")
    ):
        changes["intent"] = note.intent
    if kind == "medication" and note.issue in {"action", "denial"} and note.action:
        if note.action in {"start", "stop", "change"}:
            if note.intent in {"actual", "prescription"}:
                changes.update(action=note.action, intent=note.intent)
        else:
            changes["action"] = note.action
    if note.issue == "denial" and note.negated is not None and (
        kind in {"event", "symptom"} or kind == "medication" and note.action in {"taking", "not_taking"}
    ):
        changes["negated"] = note.negated
    if (
        kind in {"event", "symptom"} and note.issue in {"meaning", "incomplete"}
        and not item.get("code") and _literal(note.literal, quote, item["label"])
    ):
        changes["label"] = note.literal
    return changes


def _details(item, note, quote):
    """При несогласованной дозе не переносить в правку ни число, ни единицу от соседнего препарата."""
    kind = item["fact_type"]
    changes = {}
    text = _fold(quote)
    terms = _matches(text)
    if sum(t.term.fact_type == kind for t in terms) > 1:
        return changes
    if note.dose and kind == "medication" and note.issue in {"action", "dose", "incomplete"}:
        dosage = _dose(text, 0, len(text), find_time_mentions(text, None))
        if dosage.get("dose") and dosage.get("dose_text") == _fold(note.dose) and quote.count(note.dose) == 1:
            changes["dose"] = dosage["dose"]
    if note.frequency and kind in {"medication", "symptom", "event"} and not (
        kind != "medication" and re.match(r"в\s+течение\b", _fold(note.frequency))
    ):
        try:
            changes["frequency"] = quoted_frequency(note.frequency, text, terms, "frequency", kind)
        except ValueError:
            pass
    return changes


def _limited_medication(item, quote):
    """Смещение дозы за границу позиции опасно даже при единственном коде в словаре."""
    text = _fold(quote)
    meds = [hit for hit in _matches(text) if hit.term.fact_type == "medication"]
    if not meds:
        return False
    own = [hit for hit in meds if hit.term.code == item.get("code")]
    if len(own) != 1 or len(meds) != 1:
        return True
    _, end, _ = entry_bounds(text, own[0], meds, _actions(text, meds))
    return end < len(text)


def propose_changes(item, changes):
    """Объединять совместимые правки одного факта без перезаписи конкурирующих версий."""
    if item.get("review_advice") or item.get("derived") or item["fact_type"] == "diagnosis":
        return
    existing = item.get("model_suggestion", {})
    changes = {key: value for key, value in changes.items() if value != item.get(key)}
    if not changes or any(key in existing and existing[key] != value for key, value in changes.items()):
        return
    proposal = {**existing, **changes}
    try:
        corrected_value(item, proposal)
    except ValueError:
        return
    item["model_suggestion"] = proposal
    item.setdefault("review_reason", "meaning")


def annotate(item, note, quote, *, doc=None, reference=None):
    """Замечание не заменяет извлечённое значение и не означает решения врача."""
    if item["fact_type"] == "diagnosis" or item.get("derived"):
        return
    item.setdefault("review_reason", "meaning")
    item.setdefault("quality_issue", note.issue)
    if note.person or note.issue == "subject":
        _check_subject(doc, item, note)
    if note.advice:
        if note.advice == "unrelated" and note.person == "patient":
            return
        if note.advice == "condition" and item["fact_type"] in {"medication", "event"} and item.get("intent") == "prescription":
            # Само условное назначение — содержательная запись, даже если его условие не наступало.
            item["quality_issue"] = "condition"
            return
        item["review_advice"] = note.advice
        item.pop("model_suggestion", None)
        return
    if item.get("subject", "patient") != "patient" or item.get("review_reason") == "subject":
        return
    if item["fact_type"] == "medication" and _limited_medication(item, quote):
        if note.issue in {"action", "denial", "dose"}:
            return
        note = note.model_copy(update={"dose": None, "frequency": None})
    changes = _attributes(item, note, quote)
    verify_changes(item, note, quote, changes, doc, reference)
    if note.frequency or note.dose:
        changes.update(_details(item, note, quote))
    propose_changes(item, changes)
