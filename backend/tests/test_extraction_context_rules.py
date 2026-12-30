"""Контекстные границы извлечения на вымышленных примерах."""

from datetime import date

import pytest

from app.extraction.rules import extract


def _facts(text):
    return extract(text, None, "progress_note")


@pytest.mark.parametrize("name", ["уд.вес", "уд. вес", "удельный вес"])
def test_specific_gravity_kept_out_of_body_measurements(name):
    facts = _facts(f"Рост 170 см. Анализ мочи: {name} 1025.")
    assert [f["amount"] for f in facts] == [170]
    assert any(
        f.get("amount") == 70 and f["unit"] == "кг"
        for f in _facts("Пульс 65 уд. Вес 70 кг")
    )


def test_negation_after_list_and_subject_boundary():
    facts = _facts(
        "Ни депрессии, ни тревог, ничего не было. Обострений вообще нету, но тревога есть."
    )
    assert [(f["code"], f["negated"]) for f in facts] == [
        ("anxiety", True),
        ("exacerbation", True),
        ("anxiety", False),
    ]
    assert all(
        f["negated"] for f in _facts("Ни тревоги, ни обострений, ничего не было.")
    )


def test_conditional_recommendation_and_event_in_history():
    (plan,) = _facts("При обострении носить бандаж.")
    (history,) = _facts("При обострении носил бандаж.")
    assert plan["uncertain"] and plan.get("intent") != "actual"
    assert plan["review_reason"] == "meaning"
    assert plan["quality_issue"] == "condition"
    assert not history["uncertain"]
    assert "quality_issue" not in history


def test_referral_is_not_confirmation_of_admission():
    (event,) = _facts("Направлен на госпитализацию для обследования.")
    assert event.get("intent") != "actual" and event["review_reason"] == "meaning"
    assert event["quality_issue"] == "action"


def test_consultation_intent_from_context():
    (plan,) = _facts("Рекомендации:\nКонсультация эндокринолога.")
    (mention,) = _facts("Консультация пульмонолога.")
    (actual,) = _facts("Вчера был у терапевта.")
    assert plan["intent"] == "prescription" and plan["quality_issue"] == "action"
    assert mention["intent"] == "mention" and mention["review_reason"] == "meaning"
    assert actual.get("intent") not in {"prescription", "mention"}


def test_lab_grade_is_not_a_number():
    assert not _facts("Билирубин: 2+")
    (lab,) = _facts("Общий билирубин 2 мкмоль/л")
    assert lab["amount"] == 2


@pytest.mark.parametrize("phrase,code", [
    ("Дневная сонливость", "sleepiness"),
    ("Постоянно хочется спать", "sleepiness"),
    ("Сплю слишком много", "prolonged_sleep"),
    ("Гиперсомния", "hypersomnia"),
])
def test_sleep_complaints_keep_their_own_meaning(phrase, code):
    (fact,) = _facts(phrase)
    assert fact["code"] == code and fact["fact_type"] == "symptom"
    assert _facts("Мне бы поспать.") == []


def test_parenthetical_alias_keeps_one_dose_and_distinct_intakes_survive():
    text = "Продолжить приём дулоксетина (Симбалта) 60 мг."
    (med,) = _facts(text)
    assert (med["intent"], med["action"], med["dose"]) == (
        "prescription",
        "prescribed",
        "60 мг",
    )
    assert text[med["start"] : med["end"]] == text.rstrip(".")
    meds = _facts("Принимаю дулоксетин 30 мг утром и Симбалту 60 мг вечером.")
    assert [f["dose"] for f in meds] == ["30 мг", "60 мг"]


def test_continue_plan_and_current_use():
    (plan,) = _facts("Продолжать принимать сертралин 50 мг.")
    (actual,) = _facts("Продолжаю принимать сертралин 25 мг.")
    assert plan["intent"] == "prescription"
    assert (actual["intent"], actual["action"]) == ("actual", "taking")


def test_reported_intake_and_discontinuation():
    for day, text, action in [
        (3, "Пациент: Сегодня утром впервые принял сертралин 25 мг.", "taking"),
        (6, "Пациент: Сегодня прекратил принимать сертралин.", "stop"),
    ]:
        anchor = date(2026, 4, day)
        (fact,) = extract(text, anchor, "interview_transcript")
        assert (fact["action"], fact["intent"], fact["author"]) == (action, "actual", "patient")
        assert fact["date"] == anchor.isoformat()
        assert not fact["negated"]
        assert fact.get("dose") == ("25 мг" if day == 3 else None)


@pytest.mark.parametrize(
    "text, action, intent, negated",
    [
        ("Сегодня не приняла сертралин.", "not_taking", "actual", True),
        ("Сертралин не принял.", "not_taking", "actual", True),
        ("Не прекратил принимать сертралин.", "stop", "actual", True),
        ("Прекратить принимать сертралин.", "stop", "prescription", False),
        ("Врач рекомендовал принять сертралин.", "prescribed", "prescription", False),
        ("Принял решение обсудить сертралин.", "mention", "mention", False),
        ("Приняла 25 мг сертралина.", "taking", "actual", False),
        ("Прекратила пить сертралин.", "stop", "actual", False),
    ],
)
def test_perfective_medication_action(text, action, intent, negated):
    (fact,) = _facts(text)
    assert (fact["action"], fact["intent"], fact["negated"]) == (action, intent, negated)


@pytest.mark.parametrize(
    "text", ["Мать приняла сертралин.", "Мой брат прекратил принимать сертралин."]
)
def test_other_person_taking_medication(text):
    assert not extract("Пациент: " + text, None, "interview_transcript")
