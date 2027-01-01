"""Исполнители, владельцы и границы чисел в вымышленных наблюдениях."""

import pytest

from app.extraction.rules import extract
from app.extraction.study_context import independent_reading, study_scopes


def _readings(text):
    return [f for f in extract(text, None, "progress_note") if f["fact_type"] == "measurement"]


@pytest.mark.parametrize("provider", ["специалиста", "профильного специалиста", "дежурного невролога"])
def test_provider_is_not_the_owner_of_a_study(provider):
    text = f"План обследования: анализы, консультация {provider}."
    assert not study_scopes([text.lower()])
    (event,) = extract(text, None, "progress_note")
    assert event["intent"] == "prescription" and event["review_reason"] == "meaning"


@pytest.mark.parametrize("title", ["Анализы матери, консультация специалиста:", "Анализы специалиста:"])
def test_genitive_of_a_real_owner_is_preserved(title):
    assert not _readings(title + "\nГлюкоза 5 ммоль/л")


@pytest.mark.parametrize("text,amounts", [
    ("Пульс до 108 уд/мин.", [108]),
    ("У пациента пульс был до 120.", [120]),
    ("АД до 130/85.", [130, 85]),
    ("Глюкоза до 5 ммоль/л (3-6).", [5]),
])
def test_upper_bound_is_not_an_exact_value(text, amounts):
    facts = _readings(text)
    assert [f["amount"] for f in facts] == amounts
    assert all(f["comparator"] == "≤" and f.get("reference_status", "unknown") == "unknown" for f in facts)


def test_limited_heart_rate_is_not_used_for_calculation():
    rate, interval = _readings("ЧСС до 110 уд/мин, QT 400 мс.")
    assert rate["comparator"] == "≤" and "comparator" not in interval


@pytest.mark.parametrize("text,amounts", [
    ("Повышение АД до 140/90.", [140, 90]),
    ("АД повысилось до 140/90.", [140, 90]),
    ("ЧСС увеличилась до 110.", [110]),
    ("Пульс вырос до 100.", [100]),
    ("Пульс повышен до 110.", [110]),
    ("Пульс снизился до 65.", [65]),
])
def test_reached_value_is_preserved(text, amounts):
    facts = _readings(text)
    assert [f["amount"] for f in facts] == amounts
    assert all(not f.get("comparator") and not f.get("review_reason") for f in facts)


def test_unspecified_relation_requires_review():
    (fact,) = _readings("При ходьбе пульс до 110.")
    assert fact["review_reason"] == "meaning" and fact["quality_issue"] == "meaning"


def test_new_reading_after_closed_complaint_list():
    previous = "Жалобы на дрожь, тревогу вызывают соседи, иных жалоб нет"
    text = previous + ". Пульс до 110."
    assert independent_reading(previous.lower(), "пульс до 110")
    (fact,) = _readings(text)
    assert fact["comparator"] == "≤" and not fact.get("review_reason") and not fact.get("evidence")


@pytest.mark.parametrize("previous", [
    "У матери жалобы на дрожь, других жалоб нет",
    "Жалобы на дрожь, у сестры тревога, иных жалоб нет",
    "Жалобы на дрожь, о ней говорят соседи",
    "Жалобы на дрожь, тревогу испытывают они, иных жалоб нет",
])
def test_new_reading_cannot_override_a_possible_owner(previous):
    assert not independent_reading(previous.lower(), "пульс до 110")
