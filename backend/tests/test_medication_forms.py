"""Названия одного препарата, масса в таблетке и фактический приём."""

import pytest

from app.extraction.rules import extract


def _medications(text):
    return [f for f in extract(text, None, "progress_note") if f["fact_type"] == "medication"]


@pytest.mark.parametrize(
    "names,form,amount,unit",
    [
        ("Дулоксетин (Симбалта, капсулы по 30 мг)", "капсуле", "30 мг", "капс."),
        ("Золофт (сертралин, таблетки 50 мг)", "таблетке", "50 мг", "таб."),
    ],
)
def test_parenthetical_brand_and_strength_are_one_prescription(names, form, amount, unit):
    text = f"{names}: Начать приём по 1 {form} утром во время завтрака в течение 14 дней"
    (fact,) = _medications(text)
    assert (fact["action"], fact["intent"]) == ("start", "prescription")
    assert (fact["dose"], fact["strength"]) == ("1 " + unit, amount)
    assert (fact["frequency"], fact["duration_days"]) == ("утром", 14)
    assert text[fact["start"] : fact["end"]] == text


def test_independent_mentions_of_same_substance_keep_both_doses():
    facts = _medications("Принимаю сертралин 25 мг утром и Золофт 50 мг вечером.")
    assert [(f["dose"], f["frequency"]) for f in facts] == [("25 мг", "утром"), ("50 мг", "вечером")]


@pytest.mark.parametrize(
    "line,action,frequency",
    [
        ("На ночь приняла таблетку Атаракса 25 мг", "taking", "на ночь"),
        ("Утром не принял капсулу Симбалты 30 мг", "not_taking", "утром"),
        ("Утром болела голова, принял таблетку Золофта", "taking", None),
        ("Принял решение обсудить таблетки сертралина", "mention", None),
    ],
)
def test_past_action_requires_a_medication_object(line, action, frequency):
    (fact,) = _medications(line)
    assert (fact["action"], fact.get("frequency")) == (action, frequency)
    assert fact["intent"] == ("mention" if action == "mention" else "actual")
    assert fact["negated"] == (action == "not_taking")


@pytest.mark.parametrize(
    "text,intent,literal",
    [
        ("Атаракс 25 мг – 1/2 таб. вечером после еды", "mention", "1/2 таб."),
        ("Рекомендации:\nАтаракс 25 мг – 1/2 таб. вечером после еды", "prescription", "1/2 таб."),
        ("Приняла половину таблетки Атаракса 25 мг", "actual", "половину таблетки"),
        ("Принимаю сертралин 25 мг по 1/2 таблетки", "actual", "1/2 таблетки"),
    ],
)
def test_explicit_fraction_is_distinct_from_strength_and_intent(text, intent, literal):
    (fact,) = _medications(text)
    assert (fact["dose"], fact["strength"], fact["dose_text"]) == ("0,5 таб.", "25 мг", literal)
    assert fact["intent"] == intent
    assert literal in text[fact["start"] : fact["end"]]
