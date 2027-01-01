"""Проверка принадлежности дозы одной позиции перечня."""

import pytest

from app.extraction.dates import find_time_mentions
from app.extraction.dosage import _dose
from app.extraction.medication_actions import entry_bounds
from app.extraction.rules import extract
from app.extraction.term_matching import _matches
from app.facts.medication import daily_count, frequency_key


def medications(text):
    return [f for f in extract(text, None, "progress_note") if f["fact_type"] == "medication"]


@pytest.mark.parametrize("scheme", ["15 – 30 - 45 мг", "10-10-25 мг", "0-5-10 мг", "2,5–0–2,5 мг", "1-0-0-1 таб."])
def test_sequence_is_not_range_or_date(scheme):
    text = f"Назначен сертралин {scheme} вечером"
    (item,) = medications(text)
    assert item["dose"] == item["dose_text"] == scheme
    assert item["frequency"] == "вечером"
    assert item["quality_issue"] == "dose" and item["review_reason"]
    assert item["date"] is None
    assert _dose(text, 0, len(text), find_time_mentions(text, None))["dose"] == scheme


def test_distinguish_range_date_and_hidden_part():
    (item,) = medications("Сертралин 10-10-2024 г. 15-35 мг")
    assert item["date"] == "2024-10-10" and item["dose"] == "15–35 мг"
    (masked,) = medications("Сертралин ■-5-10 мг")
    assert not masked.get("dose")


@pytest.mark.parametrize("following", [
    "демолин 7,5 мг утром", "5) демолин 30 мг 6) иной 60 мг",
    "отменить т. демолин 15 мг вечером", "назначен: демолин 15 мг вечером",
    "■ 35 мг вечером", "таблетки ■ [30 мг], 15 мг вечером",
])
def test_new_entry_is_also_a_boundary_for_suggestions(following):
    own = "сертралин / золофт 25 мг * 2 р/д на ночь"
    text = f"{own} {following}"
    (item,) = medications(text)
    assert (item["dose"], item["frequency"], item["action"]) == ("25 мг", "2 р/д на ночь", "mention")
    meds = [hit for hit in _matches(text) if hit.term.fact_type == "medication"]
    assert len(meds) == 1
    assert text[:entry_bounds(text, meds[0], meds)[1]].strip() == own


def test_same_code_with_own_doses_and_different_codes_remain_separate():
    first, second = medications("Сертралин 25 мг утром / Золофт 50 мг вечером")
    assert [first["dose"], second["dose"]] == ["25 мг", "50 мг"]
    first, second = medications("Сертралин/метформин 25 мг")
    assert first["code"] != second["code"] and not first.get("dose")
    assert second["dose"] == "25 мг"


def test_heading_after_list_does_not_change_previous_entries():
    first, second = medications(
        "1) сертралин 30-30-45 мг утром 2) метформин 50 мг на ночь "
        "демолин 20 мг вечером назначен: тестолин 5 мг"
    )
    assert first["dose"] == "30-30-45 мг" and second["dose"] == "50 мг"
    assert first["action"] == second["action"] == "mention"


def test_action_between_entries_is_limited_to_following_name():
    first, second = medications("Сертралин 20 мг утром отменить т. метформин 40 мг вечером")
    assert first["action"] == "mention" and second["action"] == "stop"
    assert first["frequency"] == "утром" and second["frequency"] == "вечером"


def test_daily_amount_and_literal_distribution():
    (item,) = medications("Сертралин 30 мг сутки 2 р/д (утро, день)")
    assert item["dose"] == "30 мг/сут"
    assert item["frequency"] == "2 р/д (утро, день)"
    assert daily_count(item["frequency"]) == 2
    assert frequency_key(item["frequency"]) != frequency_key("2 р/д (утро, вечер)")


def test_past_effect_is_not_confirmation_of_current_treatment():
    (item,) = medications("После приема сертралина отмечал улучшение.")
    assert item["action"] == "mention" and item["quality_issue"] == "action"


@pytest.mark.parametrize("scheme", [
    "40 мг вечером, на вторую неделю 20 мг утром",
    "45 мг на ночь, последние 2 недели со снижением дозы на 5 мг в 1 неделю",
    "20 мг 1 р/д вечером №5, 10 мг 1 р/д вечером №4",
])
def test_steps_keep_quantities_without_assigning_total_duration(scheme):
    (item,) = medications(f"Сертралин {scheme}.")
    assert item["dose"] == item["dose_text"] == scheme
    assert item["quality_issue"] == "dose" and not item.get("duration_days")


def test_duration_after_unlisted_name_does_not_join_doses():
    (item,) = medications("Сертралин 40 мг вечером, демолин 3 недели 20 мг утром.")
    assert item["dose"] == "40 мг" and item["frequency"] == "вечером"


def test_morphological_dictionary_does_not_override_new_name():
    (item,) = medications("Сертралин 25 мг утром другой препарат 10 мг вечером.")
    assert item["dose"] == "25 мг" and item["frequency"] == "утром"


def test_strength_does_not_hide_compact_schedule():
    (item,) = medications("Сертралин [15 мг], 1-0-1 таб.")
    assert item["strength"] == "15 мг" and item["dose"] == "1-0-1 таб."
    assert item["quality_issue"] == "dose"


@pytest.mark.parametrize("heading", ["План лечения:", "План терапии (домашний) :", "План лечения ="])
def test_list_header_survives_single_empty_line(heading):
    text = heading + "\n\n- Метформин 25 мг."
    (item,) = medications(text)
    assert item["action"] == "prescribed"
    assert item["intent"] == "prescription"
    header = item["evidence"][0]
    assert text[header["start"]:header["end"]] == heading


def test_heading_does_not_cross_intermediate_statement():
    (item,) = medications("План лечения: пересмотреть после осмотра.\n\n- Метформин 25 мг.")
    assert item["action"] == "mention"


@pytest.mark.parametrize("separator", [", ", " и "])
def test_time_and_dose_before_second_name(separator):
    a, b = medications(f"Сертралин 20 мг утром{separator}вечером 50 мг метформина.")
    assert (a["dose"], a["frequency"]) == ("20 мг", "утром")
    assert (b["dose"], b["frequency"]) == ("50 мг", "вечером")
