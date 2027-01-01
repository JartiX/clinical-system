"""Границы контекста и координаты при последовательном обходе документа."""

import pytest

from app.extraction.rules import extract


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_wrapped_regimen_and_new_visit_keep_separate_context(newline):
    text = newline.join([
        "  Дата осмотра: 15.01.2025", "Рекомендации:", "", "- Сертралин 50", " мг утром.",
        "Дата осмотра: 20.01.2025", "Метформин 25 мг.",
    ])
    first, second = extract(text, None, "progress_note")
    assert (first["date"], first["intent"], first["dose"]) == ("2025-01-15", "prescription", "50 мг")
    assert [text[q["start"]:q["end"]] for q in first["evidence"]] == [
        "Рекомендации:", "- Сертралин 50" + newline + " мг утром",
    ]
    assert second["date"] == "2025-01-20" and second["intent"] == "mention"
    assert text[second["start"]:second["end"]] == "Метформин 25 мг"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_unit_continuation_does_not_consume_following_measurement(newline):
    text = "Глюкоза 5,2" + newline + "ммоль/л, АД 120/80 мм рт. ст."
    lab, upper, lower = extract(text, None, "progress_note")
    assert text[lab["start"]:lab["end"]] == "Глюкоза 5,2" + newline + "ммоль/л"
    assert [x["amount"] for x in (lab, upper, lower)] == [5.2, 120, 80]
    assert all(text[x["start"]:x["end"]] == "АД 120/80 мм рт. ст." for x in (upper, lower))


def test_answer_context_is_local_to_one_speaker_and_document():
    text = "Врач: Что принимаете?\nПациент: Сертралин 25 мг.\nВрач: Метформин 500 мг."
    answer, next_line = extract(text, None, "interview_transcript")
    assert (answer["author"], answer["intent"]) == ("patient", "actual")
    assert (next_line["author"], next_line["intent"]) == ("clinician", "mention")
    assert text[answer["start"]:answer["end"]] == "Сертралин 25 мг"
    extract("Врач: Что принимаете?", None, "interview_transcript")
    (separate,) = extract("Пациент: Сертралин 25 мг.", None, "interview_transcript")
    assert separate["intent"] == "mention"
