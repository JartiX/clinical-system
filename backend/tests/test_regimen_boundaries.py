"""Проверка самостоятельных позиций и границ режима в исходном документе."""

import pytest

from app.extraction.proposals import merge_proposals
from app.extraction.rules import extract

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client


def medications(text, doc_type="progress_note"):
    return [item for item in extract(text, None, doc_type) if item["fact_type"] == "medication"]


@pytest.mark.parametrize(("break_after_name", "separator"), [
    (" ", "; "), (" ", ", "), ("\n", "; "), ("\r\n", ";\r\n"), (" ", ";\n"),
])
def test_unlisted_position_keeps_its_dose_and_shared_action(break_after_name, separator):
    first = f"Демолекс{break_after_name}15 мг 2 раза в сутки"
    second = "Сертралин 50 мг утром"
    text = "Принимает текущую терапию — " + first + separator + second + "."
    literal, known = medications(text)
    assert (literal["dose"], literal["frequency"], literal["action"]) == ("15 мг", "2 раза в сутки", "taking")
    assert (known["dose"], known["frequency"], known["action"]) == ("50 мг", "утром", "taking")
    assert literal["term_candidate"] == "демолекс"
    assert literal["term_position"] == text.index(first)
    assert literal["review_reason"] == "meaning" and literal["code"] is None
    for item, own in ((literal, first), (known, second)):
        assert [text[q["start"]:q["end"]] for q in item["evidence"]] == ["Принимает", own]

    # Повтор того же упоминания моделью уточняет прежнюю позицию.
    proposal = {**literal, "start": text.index(first), "end": text.index(first) + len(first), "source_method": "model"}
    candidates = [literal, known]
    merge_proposals(candidates, [proposal])
    assert len(candidates) == 2


@pytest.mark.parametrize("text", [
    "Демолекс 15 мг 2 раза в сутки.",
    "Принимает порошок 15 мг 2 раза в сутки.",
    "Не принимает Демолекс 15 мг 2 раза в сутки.",
    "Принимает ■■■■■ 15 мг 2 раза в сутки.",
    "Принимает Демолекс 15 мг.",
    "Принимает Демолекс 1/0 таб. утром.",
])
def test_requires_explicit_treatment_name_and_complete_regimen(text):
    assert medications(text) == []


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_line_wrap_after_name_and_abbreviated_unit(newline):
    own = newline.join(("Метформин", "1 табл.", "вечером."))
    text = newline.join(("Рекомендации:", own, "Сертралин 50 мг утром."))
    first, second = medications(text)
    assert (first["action"], first["dose"], first["frequency"]) == ("prescribed", "1 таб.", "вечером")
    assert text[first["start"]:first["end"]] == own[:-1]
    assert (second["dose"], second["frequency"]) == ("50 мг", "утром")
    assert text[second["start"]:second["end"]] == "Сертралин 50 мг утром"


def test_next_medication_with_leading_frequency_is_its_own_line():
    first, second = medications("Сертралин 50 мг\nВечером Метформин 25 мг.")
    assert first["dose"] == "50 мг" and not first.get("frequency")
    assert (second["dose"], second["frequency"]) == ("25 мг", "вечером")


@pytest.mark.parametrize("transition", ["С ■■■■■ по", "После ■■■■■ по", "Далее по", "Затем по", "Потом"])
def test_wrapped_steps_keep_visible_regimen_without_inventing_duration(transition):
    text = f"Сертралин 20 мг утром,\n{transition} 30 мг вечером, ■■■■■ по 40 мг на ночь.\nМетформин 25 мг."
    first, second = medications(text)
    assert all(f"{dose} мг" in first["dose_text"] for dose in (20, 30))
    if "■■■■■" in transition:
        assert "40 мг" in first["dose_text"]
    assert first["quality_issue"] == "dose"
    assert not first.get("frequency") and not first.get("duration_days")
    assert second["dose"] == "25 мг"
    assert "Метформин" not in text[first["start"]:first["end"]]


def test_time_of_independent_sentence_does_not_extend_regimen():
    (item,) = medications("Назначен сертралин 50 мг\nУтром прошёл осмотр.")
    assert not item.get("frequency")


@pytest.mark.parametrize("transition", ["далее", "далее по", "затем"])
def test_dose_before_new_name_is_not_second_step_of_previous_drug(transition):
    first, second = medications(f"Сертралин 50 мг утром, {transition} 25 мг метформина вечером.")
    assert (first["dose"], first["frequency"]) == ("50 мг", "утром")
    assert (second["dose"], second["frequency"]) == ("25 мг", "вечером")


@pytest.mark.parametrize("phrase", ["Вы могли бы попробовать", "Мы можем попробовать", "Давайте попробуем"])
def test_tentative_offer_is_distinct_from_future_check(phrase):
    text = f"Врач: {phrase} сертралин.\nВрач: Мы посмотрим метформин."
    offer, check = medications(text, "interview_transcript")
    assert (offer["action"], offer["intent"], offer["uncertain"]) == ("prescribed", "prescription", True)
    assert offer["review_reason"] and not offer.get("dose")
    assert (check["action"], check["intent"]) == ("mention", "mention")


def test_same_drug_under_different_headings_preserves_own_regimen():
    text = "Обсуждалась схема замены:\n- Сертралин 20 мг утром.\n\nВ настоящее время принимает:\n\n- Сертралин 40 мг вечером."
    earlier, current = medications(text, "informant_record")
    assert (earlier["action"], earlier["dose"], earlier["frequency"]) == ("mention", "20 мг", "утром")
    assert (current["action"], current["dose"], current["frequency"]) == ("taking", "40 мг", "вечером")


def test_separated_positions_remain_available_after_reprocessing(client, engine):
    first = "Демолекс 15 мг 2 раза в сутки"
    second = "Сертралин 50 мг утром"
    upload(client, f"Принимает текущую терапию — {first}; {second}.")
    work(engine)

    def facts_by_dose():
        response = client.get(BASE + "/facts")
        response.raise_for_status()
        return {
            fact["dose"]: fact for fact in response.json()["facts"] if fact["fact_type"] == "medication"
        }

    facts = facts_by_dose()
    assert set(facts) == {"15 мг", "50 мг"}
    assert facts["15 мг"]["status"] == "unconfirmed"
    assert facts["15 мг"]["review_reason"] == "meaning"
    for dose, entry in (("15 мг", first), ("50 мг", second)):
        assert {source["quote"] for source in facts[dose]["sources"]} == {"Принимает", entry}
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    assert {
        dose: (fact["id"], fact["version"]) for dose, fact in facts_by_dose().items()
    } == {
        dose: (fact["id"], fact["version"]) for dose, fact in facts.items()
    }
