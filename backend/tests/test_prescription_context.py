"""Регрессии на границах планов, назначений и анамнеза."""

import pytest

from app.extraction.rules import extract


def _items(text):
    return extract(text, None, "specialist_consultation")


@pytest.mark.parametrize("heading", ["План лечения:", "Лечение и рекомендации:"])
def test_prescription_evidence_does_not_spread_to_history(heading):
    text = (
        f"{heading}\nТаблетки (1 месяц):\n- Сертралин 50 мг 1 капс утром.\n"
        "- Метформин 750 мг.\n\nАнамнез: Гидроксизин 20 мг."
    )
    first, second, history = _items(text)
    for item in (first, second):
        assert item["action"] == "prescribed" and item["duration_text"] == "1 месяц"
        assert text[:item["evidence"][0]["end"]] == heading
    assert (first["dose"], first["strength"]) == ("1 капс.", "50 мг")
    assert history["action"] == "mention" and not history.get("duration_text")


def test_past_tense_of_intention_is_not_proof_of_action():
    for phrase in ("Хотел пройти консультацию.", "Не собирался проходить консультацию."):
        (event,) = _items(phrase)
        assert event["intent"] == "mention"
    (event,) = _items("Консультация состоялась.")
    assert event["intent"] == "actual"


def test_explicit_diagnostic_subcode_takes_precedence_over_catalog_parent():
    (item,) = _items("F32.11 - Депрессивный эпизод средней степени.")
    assert item["code"] == "F32.11"


def test_interview_advice_and_possible_question_are_not_assertions():
    (condition,) = extract("При тревоге обсудим с вами лечение.", None, "interview_transcript")
    assert condition["uncertain"] and condition["review_advice"] == "condition"
    (question,) = extract("Расскажите. Или сильная сонливость бывает.\r\nНет, такого нет.", None, "interview_transcript")
    assert question["uncertain"] and question["review_advice"] == "question"
    assert not question["negated"] and question["author"] == "unknown"
