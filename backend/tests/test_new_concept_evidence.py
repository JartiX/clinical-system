"""Опора неизвестного понятия и отрицание внутри описания реакции."""

import pytest

from .test_language_discovery import _hit, _scan


def test_distinct_unlisted_events_can_have_opposite_polarity_in_one_quote():
    quote = "Звонил друзьям, попыток уехать не предпринимал"
    first = _hit("event", quote, "Звонил друзьям", new_term="Звонил друзьям", intent="actual")
    phrase = "попыток уехать не предпринимал"
    other = _hit("event", quote, phrase, new_term=phrase, intent="actual", negated=True, negation_scope="denied")
    # Вложенный инфинитив делает принадлежность отрицания неоднозначной.
    assert _scan(quote, other) == ([], 1)
    phrase = "поездок не совершал"
    quote = "Звонил друзьям, " + phrase
    first["event"] = quote
    other = _hit("event", quote, phrase, new_term=phrase, intent="actual", negated=True, negation_scope="denied")
    (yes, no), rejected = _scan(quote, first, other)
    assert not rejected and not yes["negated"] and no["negated"]
    assert no["term_literal"] == phrase and "term_candidate" not in no
    assert no["label"] == phrase


def test_quoted_event_is_kept_as_literal_not_as_dictionary_suggestion():
    quote = "Вчера произошёл «сбой режима»"
    phrase = "произошёл «сбой режима»"
    (item,), rejected = _scan(quote, _hit("event", quote, phrase, new_term=phrase, intent="actual"))
    assert not rejected and item["term_literal"] == phrase and "term_candidate" not in item


@pytest.mark.parametrize("kind,literal,label", [
    ("symptom", "выраженными спазмами икр", "выраженные спазмы икр"),
    ("symptom", "покалыванием пальцев", "покалывание пальцев"),
    ("event", "переезда в город", "переезд в город"),
])
def test_case_inflection_keeps_one_exact_mention(kind, literal, label):
    quote = "Рассказ о " + literal
    (item,), discarded = _scan(
        quote, _hit(kind, quote, label, new_term=literal), _hit(kind, quote, literal, new_term=literal),
    )
    assert not discarded and item["label"] == item["term_candidate"] == literal
    assert item["term_position"] == quote.index(literal) and item["code"] is None


@pytest.mark.parametrize("label", [
    "покалывание ладоней", "сильное покалывание пальцев", "пальцев покалывание", "Тремор", "ПКП",
])
def test_substitution_is_not_inflection(label):
    literal = "покалыванием пальцев"
    quote = "С покалыванием пальцев"
    assert _scan(quote, _hit("symptom", quote, label, new_term=literal)) == ([], 1)


def test_exact_anchor_is_still_required_and_code_cannot_be_bypassed():
    for quote, literal, label, attrs in [
        ("Спазмы икр", "спазм икры", "спазм икры", {}),
        ("Спазмы икр, спазмы икр", "спазмы икр", "спазм икры", {}),
        ("Спазмы икр", "спазмы икр", "спазм икры", {"code": "tremor"}),
        ("От тремора", "тремора", "тремор", {}),
    ]:
        assert _scan(quote, _hit("symptom", quote, label, new_term=literal, **attrs)) == ([], 1)


@pytest.mark.parametrize("literal", ["непроизвольно", "очень часто"])
def test_adverb_alone_does_not_name_a_finding(literal):
    assert _scan(literal, _hit("symptom", literal, literal, new_term=literal)) == ([], 1)


@pytest.mark.parametrize("literal", ["бывает", "стало ухудшаться", "плохо сплю"])
def test_predicate_without_named_subject_is_only_a_reviewable_description(literal):
    (item,), discarded = _scan(literal, _hit("symptom", literal, literal, new_term=literal))
    assert not discarded and item["review_reason"] == "meaning" and item["quality_issue"] == "incomplete"
    assert item["term_literal"] == literal and "term_candidate" not in item


@pytest.mark.parametrize("literal", ["спазмы икр", "покалывание пальцев"])
def test_intolerance_does_not_deny_parenthetical_reactions(literal):
    quote = "Препарат не переношу (спазмы икр, покалывание пальцев)"
    (item,), discarded = _scan(quote, _hit("symptom", quote, literal, new_term=literal))
    assert not discarded and not item["negated"] and item["term_position"] == quote.index(literal)
    denied = _hit("symptom", quote, literal, new_term=literal, negated=True, negation_scope="denied")
    assert _scan(quote, denied) == ([], 1)


def test_denial_inside_parentheses_still_counts():
    quote = "Препарат не переношу (спазмов икр нет)"
    denied = _hit("symptom", quote, "спазмы икр", new_term="спазмов икр", negated=True, negation_scope="denied")
    (item,), discarded = _scan(quote, denied)
    assert not discarded and item["negated"]
    assert _scan(quote, _hit("symptom", quote, "спазмы икр", new_term="спазмов икр")) == ([], 1)


@pytest.mark.parametrize("code", [None, "tremor"])
def test_known_term_is_checked_too(code):
    quote = "Препарат не переношу (тремор)"
    (item,), discarded = _scan(quote, _hit("symptom", quote, "Тремор", code=code))
    assert not discarded and not item["negated"] and item["code"] == "tremor"
    assert _scan(quote, _hit("symptom", quote, "Тремор", code=code, negated=True, negation_scope="denied")) == ([], 1)
