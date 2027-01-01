"""Проверка вымышленных реплик с отрицанием, рекомендациями и рассказом родственника."""

import json
from types import SimpleNamespace

import pytest

from app.extraction.model import model_candidates
from app.extraction.proposals import merge_proposals
from app.facts.repository import fact_key


def _read(text, quote, term, kind="symptom", **attrs):
    fields = {
        "label": term, "new_term": term, "author": "patient", "subject": "patient",
        "negated": "false", "negation_scope": "affirmed", **attrs,
    }
    hit = {kind: quote, kind + "_attributes": fields}
    doc = SimpleNamespace(text=text, doc_type="interview_transcript", doc_date=None, data_class="synthetic")
    gateway = SimpleNamespace(
        data_class="synthetic", complete=lambda prompt: json.dumps({"extractions": [hit]}, ensure_ascii=False)
    )
    return model_candidates(doc, gateway)


@pytest.mark.parametrize("title", ["голова не болит", "голова болит", "голова"])
def test_direct_denial_is_reviewable_without_suggesting_a_negated_term(title):
    quote = "У меня голова не болит"
    text = f"Пациент: {quote}. Долго не могу заснуть."
    (item,), discarded = _read(text, quote, title, negated="true", negation_scope="denied")
    assert not discarded and text[item["start"] : item["end"]] == quote
    assert item["negated"] and item["negation_scope"] == "denied" and item["review_reason"] == "meaning"
    assert item["label"] == "голова болит" and item["term_literal"] == "голова не болит"
    assert item["term_position"] == text.index("голова") and fact_key(item, "test")
    assert "term_candidate" not in item and "alias_candidate" not in item and item["code"] is None


@pytest.mark.parametrize("quote", [
    "У отца голова не болит", "Если голова не болит", "У меня голова не болит только сегодня",
    "Не уверен, что голова не болит", "Голова не болит?",
])
def test_no_denial_from_hypothesis_other_owner_or_question(quote):
    assert _read(quote, quote, "голова не болит", negated=True, negation_scope="denied") == ([], 1)


@pytest.mark.parametrize(("prefix", "quote", "term", "kind", "extra"), [
    ("Отец: Я сам страдаю мигренью. ", "Сын по ночам ходит по комнате", "ходит по комнате",
     "event", {"frequency": "по ночам"}),
    ("Сестра: ", "Брат жалуется на тошноту после завтрака", "тошноту", "symptom", {}),
    ("Брат: ", "На этой неделе он стал реже выходить из комнаты по ночам", "выходить из комнаты",
     "event", {"frequency": "реже", "negation_scope": "frequency"}),
])
def test_informant_is_not_the_patient(prefix, quote, term, kind, extra):
    text = prefix + quote + "."
    items, discarded = _read(text, quote, term, kind, author="informant", subject="unclear", **extra)
    candidates = []
    merge_proposals(candidates, items)
    (item,) = candidates
    assert not discarded and text[item["start"] : item["end"]] == quote
    assert item["subject"] == "unclear" and item["review_reason"] == "subject"
    assert item["author"] == "informant" and item.get("frequency") == extra.get("frequency")


@pytest.mark.parametrize("prefix", ["Врач: Я сам страдаю мигренью. ", "Отец: Устал.\n", "Отец: Устал. Пациент: "])
def test_other_turn_does_not_authorize_an_informant(prefix):
    quote = "Сын по ночам ходит по комнате"
    assert _read(prefix + quote, quote, "ходит по комнате", "event", author="informant",
                 subject="unclear", frequency="по ночам") == ([], 1)


def test_father_cannot_be_relabelled_as_patient_or_lend_his_symptom():
    quote = "Я сам страдаю мигренью"
    text = f"Отец: {quote}. Сын по ночам ходит по комнате."
    items, discarded = _read(text, quote, "мигренью", author="informant", subject="other")
    candidates = []
    merge_proposals(candidates, items)
    assert not discarded and not candidates
    assert _read(text, "Сын по ночам ходит по комнате", "ходит по комнате", "event") == ([], 1)


@pytest.mark.parametrize(("quote", "term", "kind"), [
    ("При ухудшении состояния обратиться в дежурный стационар", "дежурный стационар", "event"),
    ("При ухудшении состояния обратиться в дежурный стационар", "ухудшении состояния", "symptom"),
    ("Местно при болях - мазь", "болях", "symptom"),
])
def test_conditional_instruction_is_not_an_observation(quote, term, kind):
    assert _read(quote, quote, term, kind) == ([], 1)
    assert _read(quote, quote, term, kind, uncertain=True) == ([], 1)


def test_actual_event_with_condition_is_kept():
    quote = "При болях обратился в дежурный стационар"
    (item,), discarded = _read(quote, quote, "дежурный стационар", "event")
    assert not discarded and item["review_reason"] == "meaning"


@pytest.mark.parametrize("issue", ["meaning", "incomplete", "произвольный текст"])
def test_issue_is_only_a_known_review_hint(issue):
    quote = "Звенит в ушах по вечерам"
    (item,), discarded = _read(quote, quote, "Звенит в ушах", quality_issue=issue)
    assert not discarded and item["review_reason"] == "meaning"
    assert item.get("quality_issue") == (issue if issue in ("meaning", "incomplete") else None)
