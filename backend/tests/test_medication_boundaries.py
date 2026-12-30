"""У каждого упоминания лекарства свои действие, доза, время и условие."""

import pytest

from app.extraction.rules import extract
from app.facts.courses import summarize
from app.facts.medication import daily_count


def medications(text):
    return [f for f in extract(text, None, "progress_note") if f["fact_type"] == "medication"]


@pytest.mark.parametrize("text", [
    "Утром принимаю сертралин 25 мг, вечером метформин 50 мг.",
    "Принимаю сертралин 25 мг утром, вечером метформин 50 мг.",
    "Принимаю сертралин 25 мг утром и метформин 50 мг вечером.",
])
def test_same_action_distinct_schedules(text):
    drugs = medications(text)
    assert [(d["action"], d["dose"], d["frequency"]) for d in drugs] == [
        ("taking", "25 мг", "утром"), ("taking", "50 мг", "вечером"),
    ]


@pytest.mark.parametrize("time", ["н/н", "н/ночь", "утром и вечером", "утром, днем, вечером",
                                  "1 раз в сутки (вечер)", "в 22:00", "х 2 р", "в обед"])
def test_keep_time_without_assuming_daily_count(time):
    (item,) = medications(f"Сертралин 50 мг {time}.")
    assert item["frequency"] == time
    assert daily_count(time) == (1 if time.startswith("1 раз") else None)


def test_following_drug_outside_dictionary_cannot_change_prior_action_or_dose():
    (first,) = medications("Сертралин утром, отменить т. синтетолин 50 мг вечером.")
    assert first["action"] == "mention" and first["frequency"] == "утром" and not first.get("dose")
    (last,) = medications("Препарат 25 мг, сертралин по потребности.")
    assert not last.get("dose")
    (refusal,) = medications("Отказывается от приема препарата сертралин, который предлагают, предпочитает свой препарат 75 мг н/н.")
    assert refusal["action"] == "not_taking" and refusal["negated"]
    assert not refusal.get("dose") and not refusal.get("frequency")


def test_titration_and_competing_doses_require_review():
    (change,) = medications("Титровать дозы т. Сертралин 75 мг 2 р/д 50 мг вечером, 25 мг на ночь.")
    assert (change["action"], change["intent"], change["quality_issue"]) == ("change", "prescription", "dose")
    (split,) = medications("Сертралин 25 мг в сутки 12,5 утром и 12,5 днем.")
    assert split["dose"] == "25 мг/сут" and split["frequency"] == "12,5 утром и 12,5 днем"
    assert split["review_reason"] and split["quality_issue"] == "dose"


def test_symptom_course_and_past_dose_are_not_new_prescriptions():
    (item,) = medications("После приема сертралина отмечает снижение выраженности жалоб.")
    assert item["action"] == "mention"
    (past,) = medications("После увеличения дозы сертралина стало хуже.")
    assert past["action"] == "mention" and past["quality_issue"] == "action"
    (other,) = medications("Подключить к работе коллегу, сертралин упомянут лишь в анамнезе.")
    assert other["action"] == "mention"
    (add,) = medications("Подключить т. Сертралин 25 мг вечером.")
    assert add["action"] == "start" and add["intent"] == "prescription"


def test_condition_is_not_a_standing_prescription():
    (item,) = medications("Назначен сертралин 25 мг на ночь при нарушении сна.")
    assert item["frequency"] == "на ночь" and item["reason"] == "при нарушении сна"
    assert item["quality_issue"] == "condition" and item["review_reason"]
    assert not summarize([item])["courses"]
