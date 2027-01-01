"""Проверки поиска новых выражений на ответах синтетического шлюза."""

import json
from types import SimpleNamespace

import pytest

from app.extraction.model import model_candidates


def _hit(kind, quote, label, **attrs):
    return {
        kind: quote,
        kind + "_attributes": {
            "label": label,
            "author": "patient",
            "subject": "patient",
            "negation_scope": "affirmed",
            "negated": False,
            **attrs,
        },
    }


def _scan(text, *hits):
    doc = SimpleNamespace(
        text=text,
        data_class="synthetic",
        doc_type="interview_transcript",
        doc_date=None,
    )
    gateway = SimpleNamespace(
        data_class="synthetic",
        complete=lambda _prompt: json.dumps({"extractions": hits}, ensure_ascii=False),
    )
    return model_candidates(doc, gateway)


def test_alias_suggests_known_concept_without_coding_fact():
    quote = "По утрам руки ходуном ходят"
    phrase = "руки ходуном ходят"
    (fact,), discarded = _scan(quote, _hit("symptom", quote, "Тремор", alias_candidate=phrase))
    assert discarded == 0
    assert fact["label"] == fact["term_candidate"] == phrase and fact["code"] is None
    assert fact["alias_candidate"] == {
        "phrase": phrase,
        "label": "Тремор",
        "code": "tremor",
    }
    assert fact["term_position"] == quote.index(phrase)
    assert fact["review_reason"] == "meaning"


@pytest.mark.parametrize(
    "kind,quote,label,phrase,extra",
    [
        ("symptom", "Руки ходуном ходят", "Тремор", "руки ходуном ходят", {}),
        ("symptom", "Руки ходуном ходят", "Другое понятие", "Руки ходуном ходят", {}),
        (
            "symptom",
            "Руки ходуном ходят",
            "Тремор",
            "Руки ходуном ходят",
            {"code": "tremor"},
        ),
        (
            "symptom",
            "Руки ходуном ходят",
            "Тремор",
            "Руки ходуном ходят",
            {"new_term": "Руки"},
        ),
        ("symptom", "Тремор", "Тремор", "Тремор", {}),
        ("symptom", "Меня зовут Демо", "Тремор", "Меня зовут Демо", {}),
        ("symptom", "Нет неприятного гула", "Тремор", "неприятного гула", {}),
        (
            "diagnosis",
            "По утрам руки ходуном ходят",
            "Бронхиальная астма",
            "руки ходуном ходят",
            {},
        ),
    ],
)
def test_alias_needs_exact_novel_phrase_and_known_non_diagnostic_target(kind, quote, label, phrase, extra):
    assert _scan(quote, _hit(kind, quote, label, alias_candidate=phrase, **extra)) == (
        [],
        1,
    )


def test_repeated_quote_can_identify_both_occurrences_by_literal_surroundings():
    quote = "Утром руки ходуном ходят"
    before_first = "На первом визите. "
    before_second = "На другом визите. "
    first = before_first + quote
    second = before_second + quote
    text = first + ".\n" + second + "."
    fact = _hit("symptom", quote, "Тремор", alias_candidate="руки ходуном ходят")
    assert _scan(text, fact) == ([], 1)
    found, discarded = _scan(
        text,
        _hit(
            "symptom",
            quote,
            "Тремор",
            alias_candidate="руки ходуном ходят",
            quote_anchor=first,
        ),
        _hit(
            "symptom",
            quote,
            "Тремор",
            alias_candidate="руки ходуном ходят",
            quote_anchor=second,
        ),
    )
    assert not discarded and [f["start"] for f in found] == [
        text.index(quote),
        text.rindex(quote),
    ]
    assert all(text[f["start"] : f["end"]] == quote for f in found)


def test_discovers_literal_medication_beside_known_one_but_keeps_dose_boundaries():
    quote = "Я принимаю сертралин 50 мг и тестолин 25 мг"
    attrs = {"action": "taking", "intent": "actual", "new_term": "тестолин"}
    (fact,), discarded = _scan(quote, _hit("medication", quote, "тестолин", dose="25 мг", **attrs))
    assert not discarded and fact["term_candidate"] == "тестолин" and fact["dose"] == "25 мг"
    assert _scan(quote, _hit("medication", quote, "тестолин", dose="50 мг", **attrs)) == ([], 1)


def test_discovers_literal_measurement_beside_known_one():
    quote = "Врач: Вес 80 кг, демопоказатель 12,5 ммоль/л"
    attrs = {"new_term": "демопоказатель", "unit": "ммоль/л", "author": "clinician"}
    (fact,), discarded = _scan(quote, _hit("measurement", quote, "демопоказатель", amount=12.5, **attrs))
    assert not discarded and fact["amount"] == 12.5 and fact["code"] is None
    assert _scan(quote, _hit("measurement", quote, "демопоказатель", amount=80, **attrs)) == ([], 1)


def test_discovers_literal_symptom_in_question_with_explicit_answer():
    quote = "Врач: Звон в ушах бывает?\nПациент: Да, по вечерам"
    attrs = {
        "new_term": "Звон в ушах",
        "assertion": "Да, по вечерам",
        "frequency": "по вечерам",
    }
    (fact,), discarded = _scan(quote, _hit("symptom", quote, "Звон в ушах", **attrs))
    assert not discarded and fact["term_candidate"] == "Звон в ушах" and fact["frequency"] == "по вечерам"
    assert quote[fact["_assertion_start"] : fact["end"]] == attrs["assertion"]
    unrelated = quote.replace("Да, по вечерам", "Не помню, был занят")
    attrs["assertion"] = "Не помню, был занят"
    assert _scan(unrelated, _hit("symptom", unrelated, "Звон в ушах", **attrs)) == (
        [],
        1,
    )


def test_long_transcript_keeps_whole_passage_and_rejects_trimmed_assertion():
    phrase = "звон в ушах"
    assertion = "в последнее время у меня звон в ушах"
    text = "до начала разговора мы перечисляли обычные дела " * 22 + assertion
    (fact,), discarded = _scan(text, _hit("symptom", text, phrase, new_term=phrase))
    assert not discarded and text[fact["start"] : fact["end"]] == text
    assert text[fact["term_position"] :][: len(phrase)] == phrase
    assert _scan(text, _hit("symptom", assertion, phrase, new_term=phrase)) == ([], 1)


def test_new_term_after_third_party_is_held_with_substantiated_subject():
    previous = "Теперь о моей сестре."
    quote = "Вечером шум в ушах"
    phrase = "шум в ушах"
    text = previous + " " + quote
    (unclear,), discarded = _scan(text, _hit("symptom", quote, phrase, new_term=phrase))
    assert not discarded and unclear["subject"] == "unclear" and unclear["review_reason"] == "subject"
    (other,), discarded = _scan(
        text,
        _hit(
            "symptom",
            quote,
            phrase,
            new_term=phrase,
            subject="other",
            subject_context=previous,
        ),
    )
    assert not discarded and other["subject"] == "other" and other["review_reason"] == "subject"
    span = other["_subject_evidence"]
    assert text[span["start"] : span["end"]] == previous


def test_doseless_untested_verb_does_not_prove_intake():
    quote = "Тестолин я выбросил"
    attrs = {
        "new_term": "Тестолин",
        "action": "taking",
        "intent": "actual",
        "action_evidence": "выбросил",
    }
    assert _scan(quote, _hit("medication", quote, "Тестолин", **attrs)) == ([], 1)


def test_shared_medication_action_can_carry_a_literal_schedule_but_not_another_verb():
    quote = "Я принимаю сертралин и тестолин по утрам"
    attrs = {
        "action": "taking",
        "intent": "actual",
        "new_term": "тестолин",
        "frequency": "по утрам",
    }
    (fact,), discarded = _scan(quote, _hit("medication", quote, "тестолин", **attrs))
    assert not discarded and fact["frequency"] == "по утрам"
    misleading = "Я принимаю сертралин и тестолин выбросил по утрам"
    assert _scan(misleading, _hit("medication", misleading, "тестолин", **attrs)) == (
        [],
        1,
    )


@pytest.mark.parametrize("verb", ["выбросил", "купил", "забыл", "не глотаю"])
def test_known_drug_unrelated_or_negated_action_does_not_prove_intake(verb):
    quote = f"Сертралин я {verb}"
    attrs = {"action": "taking", "intent": "actual"}
    assert _scan(quote, _hit("medication", quote, "Сертралин", **attrs)) == ([], 1)
    assert _scan(
        quote,
        _hit("medication", quote, "Сертралин", action_evidence=verb.split()[-1], **attrs),
    ) == ([], 1)


@pytest.mark.parametrize("quote", ["Шум в ушах отсутствует", "Отрицаю шум в ушах"])
def test_explicit_denial_cannot_be_reported_as_an_affirmed_new_symptom(quote):
    assert _scan(quote, _hit("symptom", quote, "шум в ушах", new_term="шум в ушах")) == ([], 1)


@pytest.mark.parametrize("answer", ["Да, не бывает", "Да, у сестры"])
def test_reply_must_not_contradict_positive_patient_assertion(answer):
    quote = "Врач: Звон в ушах бывает? Пациент: " + answer
    attrs = {"new_term": "Звон в ушах", "assertion": answer}
    assert _scan(quote, _hit("symptom", quote, "Звон в ушах", **attrs)) == ([], 1)


def test_repeated_anchored_proposal_only_appears_once():
    quote = "Руки ходуном ходят"
    text = "Первый визит. " + quote
    proposal = _hit("symptom", quote, "Тремор", quote_anchor=text, alias_candidate=quote)
    (fact,), _ = _scan(text, proposal, proposal)
    assert fact["term_position"] == text.index(quote)
    assert fact["alias_candidate"]["code"] == "tremor"


def test_speaker_prefix_does_not_hide_third_party_or_publish_alias():
    previous = "Теперь о моей сестре."
    quote = "Руки ходуном ходят"
    text = previous + "\nПациент: " + quote
    (fact,), discarded = _scan(text, _hit("symptom", quote, "Тремор", alias_candidate=quote))
    assert not discarded and fact["subject"] == "unclear" and fact["review_reason"] == "subject"
    assert "alias_candidate" not in fact
    span = fact["_subject_evidence"]
    assert text[span["start"] : span["end"]] == previous
