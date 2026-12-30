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


@pytest.mark.parametrize("specialty", ["невролога", "гастроэнтеролога", "врача по профилю"])
def test_referral_regardless_of_specialty(specialty):
    (plan,) = _facts(f"Рекомендована консультация {specialty}.")
    assert plan["intent"] == "prescription" and plan["quality_issue"] == "action"
    (summary,) = _facts("Итог консультации: рекомендовано наблюдение.")
    assert summary["intent"] == "mention"


def test_negation_can_refer_to_an_event_ending_or_to_its_occurrence():
    (ongoing,) = _facts("Обострение не проходило.")
    assert not ongoing["negated"] and ongoing["quality_issue"] == "denial"
    assert _facts("Обследование не проводилось. Госпитализация не состоялась.")[-1]["negated"]
    assert _facts("Сертралин отменён из-за плохой переносимости.")[0]["intent"] == "actual"
    assert _facts("Отменить сертралин.")[0]["intent"] == "prescription"
    (drug,) = _facts("Начала часто читать, после приема сертралина почувствовала улучшение.")
    assert drug["action"] != "start"
    (disease,) = _facts("Бронхиальная астма. Анамнез: осмотр в 2007 г.")
    assert disease["precision"] == "unknown"
    (episode,) = _facts("Бронхиальная астма лёгкой степени, анамнез жизни: 2011 г.")
    assert episode["precision"] == "unknown"
    (medication,) = _facts("Отменить т. синтетолин 25 мг, титровать т. тестолин 10 мг, т. Метформин 25 мг.")
    assert medication["action"] != "stop"
    (known,) = _facts("Отменить т. Метформин 25 мг.")
    assert known["action"] == "stop"
    assert not _facts("непр билирубин 3,2")
    assert not _facts("прям. билирубин 3,2")
    assert not _facts("Гемоглобин 1■■■ г/л")
    assert not _facts("Исход госпитализации: выписан - 1, переведён - 2.")
    assert len(_facts("Госпитализации: выписан. Результат госпитализации: улучшение.")) == 2
    assert len(_facts("Госпитализации: выписан, результат госпитализации: улучшение.")) == 1
    assert _facts("После госпитализации появилась тревога.")[0]["intent"] == "mention"
    assert not _facts("12:45 : Консультация\nДата консультации: ■■■■")
    (referral,) = _facts("Консультации специалистов. Направляется на консультацию невролога.")[-1:]
    assert referral["intent"] == "prescription"


def test_lab_grade_is_not_a_number():
    assert not _facts("Билирубин: 2+")
    (lab,) = _facts("Общий билирубин 2 мкмоль/л")
    assert lab["amount"] == 2


def test_continued_unit_keeps_original_offsets_and_does_not_consume_a_new_reading():
    source = "СОЭ 5\r\nмм/ч. Гемоглобин 135\nг/л."
    first, second = _facts(source)
    assert first["unit"] == "мм/ч" and second["unit"] == "г/л"
    assert source[first["start"]:first["end"]] == "СОЭ 5\r\nмм/ч"
    assert source[second["start"]:second["end"]] == "Гемоглобин 135\nг/л"
    first, second = _facts("СОЭ 5\nГемоглобин 133 г/л")
    assert not first["unit"] and second["amount"] == 133


def test_subcode_next_to_its_title_does_not_invent_a_second_diagnosis():
    (item,) = _facts("Диагноз: F32.11. Депрессивный эпизод средней степени.")
    assert item["code"] == "F32.11" and item["review_reason"] == "meaning"
    assert len(_facts("Диагноз: F32.11. Паническое расстройство.")) == 2


def test_column_unit_fraction_and_age_groups_are_not_interchangeable():
    rows = _facts(
        "Тромбоциты | 25 | %\nПоказатель тромбоцитов | 12 | fL\n"
        "PLT Тромбоциты | 250 | 10^9/л\nГемоглобин | 145 | г/л | 60-80 : 115-170<br>18-40 : 110-160"
    )
    assert [f["amount"] for f in rows] == [250, 145]
    assert rows[-1]["reference_status"] == "unknown"
    assert [f["amount"] for f in _facts("Непрямой билирубин 7,5; прям билирубин 3,5; общий билирубин 11.")] == [11]
    assert [f["amount"] for f in _facts("Рост 1 66. Вес 55 кг.")] == [55]
    (reading,) = _facts("Гемоглобин 133 (г/л) (120-151)")
    assert reading["unit"] == "г/л" and reading["reference_status"] == "within"


def test_prescription_strength_and_unknown_following_drug():
    for mass in ("50", "■■■0"):
        (drug,) = _facts(f"Сертралин [{mass} мг], 12.5 мг вечером.")
        assert drug["dose"] == "12,5 мг"
        assert drug.get("strength") == ("50 мг" if mass == "50" else None)
    (drug,) = _facts("Флувоксамин 1т/вечер, синтетолин 250мг х 2р/д.")
    assert not drug.get("dose") and not drug.get("frequency")
    (known,) = _facts("Назначен метформин, в суточной дозе 500 мг.")
    assert known["dose"] == "500 мг"
    drugs = _facts("Добавить т. Сертралин 50 мг, отменить т.Метформин 25 мг.")
    assert [(f["action"], f["dose"]) for f in drugs] == [("start", "50 мг"), ("stop", "25 мг")]


def test_wrapped_denials_plans_and_subject():
    (symptom,) = _facts("Тревогу на\nмомент осмотра отрицает.")
    assert symptom["negated"]
    assert _facts("Я не госпитализировался.")[0]["negated"]
    assert _facts("Госпитализация не проводилась.")[0]["negated"]
    assert not _facts("Лечение без эффекта Бронхиальная астма.")[0]["negated"]
    assert _facts("Сертралин 50 мг при бессоннице.")[-1]["quality_issue"] == "condition"
    assert all(f.get("review_reason") != "subject" for f in _facts("Жалобы: страх людей, бессонница."))
    assert not extract("Была тревога,\nверно?", None, "interview_transcript")
    assert _facts("Может быть, сейчас обострение.")[0]["uncertain"]
    assert _facts("Бронхиальная астма — отриц.")[0]["negated"]
    assert not _facts("Я не определяю сроки госпитализации.")[0]["negated"]
    assert _facts("На госпитализацию настроена.")[0]["intent"] == "mention"
    assert _facts("Госпитализация состоялась.")[0].get("intent") != "mention"
    assert not _facts("Тревога, на сон жалоб нет.")[0]["negated"]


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
