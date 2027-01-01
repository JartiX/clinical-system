"""Проверка опорного фрагмента для спорной правки. Семантическую связь оценивает модель."""

from collections import defaultdict

from ..facts.schema import corrected_value
from .event_intent import prospective_action
from .intake_period import supported_period
from .language import CLINICAL_TYPES, language, reported_author, speaker
from .medication_actions import _actions, _list_heading
from .model_context import supported_action
from .reporting import asserted_author
from .term_matching import _fold


def author_supported(doc, item, quote, proposed):
    """Отличать слова пациента от осмотра, записанного врачом, и от слов третьего лица."""
    text = _fold(quote)
    if doc is not None and (role := asserted_author(doc.text, getattr(doc, "doc_type", None), item)):
        return role == proposed
    author = reported_author(text, speaker(text)[0])
    if author:
        return author == proposed
    kind = getattr(doc, "doc_type", None)
    if kind in {"informant_interview", "informant_record"}:
        return proposed == "informant"
    if proposed == "informant":
        return False
    if doc is None or item.get("author") in {None, "unknown"}:
        return True
    if kind in CLINICAL_TYPES:
        return proposed == "clinician" and (item.get("intent") == "prescription" or item.get("qualitative"))
    return False


def related_action(item, quote, requested, reference=None):
    """Проверить новую трактовку действия в цитате или соседней рубрике назначения."""
    if requested == item.get("action") or requested == "mention":
        return True
    if item.get("uncertain") or "?" in quote or item.get("intent") == "prescription" and requested == "taking":
        return False
    text = _fold(quote)
    markers = _actions(text)
    if any(a.action == requested for a in markers):
        return True
    if markers:
        return False
    if requested == "prescribed" and _list_heading(text) and _list_heading(text)[0] == "prescription":
        return True
    if not reference:
        return False
    anchor = _fold(reference)
    heading = _list_heading(anchor)
    if heading:
        return (requested, heading[0]) in {("taking", "actual"), ("prescribed", "prescription")}
    if requested == "prescribed" and language()["treatment_heading"].fullmatch(anchor):
        return True
    return supported_action(requested, anchor, text)


def verify_changes(item, note, quote, changes, doc, reference=None):
    """Неподтверждённое поле не мешает предложить другие согласованные поля."""
    if "author" in changes and not author_supported(doc, item, quote, changes["author"]):
        changes.pop("author")
    if item["fact_type"] == "event" and changes.get("intent") == "actual" and prospective_action("", _fold(quote)):
        changes.pop("intent")
    if item["fact_type"] != "medication":
        return
    action = changes.get("action")
    if item.get("action") in {"start", "stop", "change"} and action == "prescribed":
        changes.pop("action")
        if item.get("intent") != "prescription" and note.intent == "prescription" and related_action(
            item, quote, action, reference,
        ):
            changes["intent"] = "prescription"
    elif action and not related_action(item, quote, action, reference):
        for key in ("action", "intent", "negated"):
            changes.pop(key, None)
    action = changes.get("action", item.get("action"))
    if action in {"taking", "not_taking"}:
        text = _fold(quote)
        period = supported_period(text, action, _actions(text))
        if period and (period == note.intake_period or "action" in changes):
            changes["intake_period"] = period


def _identity(item):
    return tuple(item.get(k) for k in (
        "fact_type", "code", "label", "author", "date", "dose", "action", "intent", "frequency",
        "amount", "unit", "intake_period", "strength", "duration_text",
    )) + (bool(item.get("negated")), bool(item.get("uncertain")), item.get("subject", "patient"))


def prevent_duplicate_edits(candidates):
    """Не предлагать преобразовать запись в уже имеющуюся с тем же точным основанием."""
    by_span = defaultdict(list)
    for item in candidates:
        evidence = tuple(sorted((q["start"], q["end"]) for q in (item.get("evidence") or [item])))
        by_span[evidence].append(item)
    for group in by_span.values():
        if len(group) < 2:
            continue
        seen = {_identity(item) for item in group}
        for item in group:
            if not (patch := item.get("model_suggestion")):
                continue
            try:
                fixed = corrected_value(item, patch)
            except ValueError:
                item.pop("model_suggestion")
                continue
            if _identity(fixed) in seen and _identity(fixed) != _identity(item):
                item.pop("model_suggestion")
                item.setdefault("review_reason", "meaning")
                item.setdefault("quality_issue", "meaning")
            else:
                seen.add(_identity(fixed))
