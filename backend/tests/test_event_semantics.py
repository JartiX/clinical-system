"""Отдельные проверки условий, намерений и уже совершённых действий."""

from datetime import date

import pytest

from app.extraction.language import subject_of
from app.extraction.rules import extract


def _read(text):
    return extract(text, date(2026, 2, 1), "progress_note")


@pytest.mark.parametrize("text", [
    "На госпитализацию настроена.",
    "Пациент настроен на консультацию.",
    "На консультацию настроен положительно.",
    "Обсуждалась возможность госпитализации.",
    "Временное усиление тревоги.",
])
def test_mention_does_not_confirm_action_or_borrow_a_date(text):
    (item,) = _read(text)
    assert item["intent"] == "mention" and item["date"] is None
    assert item["review_reason"] == "meaning" and not item.get("review_advice")
    assert text[item["start"]:item["end"]] == text.rstrip(".")


@pytest.mark.parametrize("line", [
    "При временном усилении тревоги обратиться к врачу.",
    "В случае возникновения тревоги обратиться к врачу.",
    "При обострении носить бандаж.",
    "Если тревога усилится, позвонить врачу.",
    "При тревоге рекомендовано обратиться к дежурному специалисту.",
    "При треморе, тревоге рекомендовано обратиться к врачу.",
])
def test_pure_condition_is_only_a_review_candidate(line):
    facts = _read(line)
    assert len(facts) == (2 if "треморе" in line else 1)
    for item in facts:
        assert item["quality_issue"] == item["review_advice"] == "condition"
        assert item["uncertain"] and item["review_reason"] == "meaning" and item["date"] is None
        if item["fact_type"] == "event":
            assert item["intent"] == "mention"


@pytest.mark.parametrize("text", [
    "При бессоннице рекомендована консультация.",
    "Рекомендована консультация при бессоннице.",
    "При обострении консультация назначена на 19.03.2027.",
    "При усилении тревоги рекомендована консультация.",
])
def test_plan_has_its_own_scope(text):
    facts = _read(text)
    (condition,) = [item for item in facts if item.get("review_advice") == "condition"]
    (action,) = [item for item in facts if item["code"] == "consultation"]
    assert condition["date"] is None
    assert action["intent"] == "prescription" and not action.get("review_advice")
    if "19.03" in text:
        assert action["date"] == "2027-03-19"


def test_reported_time_survives_without_fabricated_date():
    (item,) = _read("После госпитализации в 2024 году усилилась тревога.")[:1]
    assert item["intent"] == "mention" and item["date"] == "2024-01-01"
    assert item["precision"] == "year"
    (conditional,) = _read("Если 12.02.2025 появится тревога, обратиться за помощью.")
    assert conditional["date"] == "2025-02-12" and conditional["uncertain"]


@pytest.mark.parametrize("text", [
    "При обострении носил бандаж.",
    "При тревоге принимал сертралин 50 мг.",
    "Сертралин 50 мг принимал при тревоге.",
    "При бессоннице проявляется тревога.",
    "Тревога временно усилилась.",
    "При консультации была выявлена тревога.",
])
def test_anamnesis_is_not_an_instruction(text):
    facts = _read(text)
    assert facts
    assert all(not f.get("review_advice") for f in facts)
    assert all(f.get("quality_issue") != "condition" for f in facts if f["fact_type"] != "medication")


def test_role_of_recipient_and_referral():
    assert subject_of("при тревоге врач рекомендовал обратиться к терапевту", "clinician") == "patient"
    assert subject_of("врачу рекомендован сертралин", "clinician") == "other"
    assert subject_of("у врача выявлена тревога", "clinician") == "other"
    (visit,) = _read("На консультацию направлена.")
    assert visit["intent"] == "prescription"
    (attended,) = _read("Консультация состоялась.")
    assert attended["intent"] == "actual" and attended["date"] == "2026-02-01"
