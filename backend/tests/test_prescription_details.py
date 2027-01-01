"""Детали назначения, их независимая правка и сохранение при повторном разборе."""

import pytest

from app.extraction.prescription_duration import heading_duration
from app.extraction.rules import extract
from app.facts.evidence import fact_key
from app.facts.medication import daily_count
from app.facts.schema import corrected_value

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client


def medication(text):
    (item,) = [row for row in extract(text, None, "progress_note") if row["fact_type"] == "medication"]
    return item


@pytest.mark.parametrize("unit", ["капс", "капс.", "капсуле"])
def test_capsule_count_and_month(unit):
    text = f"Таблетки (1 месяц): Прегабалин (Лирика) 75 мг 1 {unit} 1 раз в день"
    item = medication(text)
    assert (item["strength"], item["dose"], item["frequency"]) == ("75 мг", "1 капс.", "1 раз в день")
    assert item["duration_text"] == "1 месяц"
    assert not item.get("duration_days")
    assert text[item["start"]:item["end"]] == text


def test_repeated_doses_and_alternatives_are_not_a_single_dose():
    text = (
        "Дулоксетин (Симбалта, капсулы по 30 мг): Начать приём по 1 капсуле утром в течение 14 дней, "
        "далее — по 2 капсулы утром во время завтрака или по 1 капсуле утром и вечером от 3 до 6 месяцев"
    )
    item = medication(text)
    assert item["strength"] == "30 мг"
    assert not any(item.get(k) for k in ("dose", "frequency", "duration_days", "duration_text"))
    assert (item["review_reason"], item["quality_issue"]) == ("meaning", "dose")
    assert text[item["start"]:item["end"]] == text


@pytest.mark.parametrize("scheme", [
    "[50 мг], 1 таб. утром или 2 таб. вечером 2 месяца",
    "50 мг 1 таб. утром 14 дней, далее 2 вечером 2 месяца",
    "50 мг 1 таб. утром либо по 2 таб. вечером",
])
def test_alternative_dose_does_not_inherit_the_first_step(scheme):
    item = medication("Сертралин " + scheme)
    assert item["strength"] == "50 мг" and item["quality_issue"] == "dose"
    assert not any(item.get(k) for k in ("dose", "duration_text", "duration_days", "frequency"))


def test_abbreviated_frequency_is_not_daily():
    item = medication("Tab. Venlafaxini (Венлафаксин) 75 мг 2 р.")
    assert item["dose"] == "75 мг" and item["frequency"] == "2 р."
    assert daily_count(item["frequency"]) is None


@pytest.mark.parametrize("term,days", [
    ("2 недели", 14), ("14 дней", 14), ("2–3 дня", None), ("от 3 до 6 месяцев", None), ("1 год", None),
])
def test_explicit_duration(term, days):
    item = medication("Назначен сертралин 50 мг 1 табл. утром на " + term)
    assert item["dose"] == "1 таб." and item["strength"] == "50 мг"
    assert item["duration_text"] == term and item.get("duration_days") == days


@pytest.mark.parametrize("suffix", ["через 2 месяца", "раз в 3 дня", "2 месяца назад", "контроль через 2 недели", "с тех пор прошло 2 года"])
def test_unrelated_intervals(suffix):
    item = medication("Сертралин 50 мг " + suffix)
    assert not item.get("duration_text") and not item.get("duration_days")


def test_only_attributable_duration_and_identity():
    assert heading_duration("Капсулы (2 недели):") == "2 недели"
    assert heading_duration("Бессонница (2 месяца):") is None
    item = medication("Таблетки (1 месяц): сертралин 50 мг на 14 дней")
    assert item.get("review_reason") and not item.get("duration_days")
    assert fact_key(dict(item, duration_text="2 месяца"), "test") != fact_key(dict(item, duration_text="месяц"), "test")


def test_edit_independent_details_and_clear_legacy_days():
    item = medication("Сертралин 50 мг 1 табл. утром на 2 недели")
    changed = corrected_value(item, {"dose": "2 таб."})
    assert changed["strength"] == "50 мг" and changed["duration_days"] == 14
    assert "dose_text" not in changed
    updated = corrected_value(changed, {"strength": "25 мг", "duration_text": "1 месяц"})
    assert not updated.get("duration_days") and updated["dose"] == "2 таб."
    updated = corrected_value(updated, {"duration_text": "3 дня", "strength": None})
    assert updated["duration_days"] == 3 and not updated.get("strength")
    updated.pop("duration_text")
    assert not corrected_value(updated, {"duration_text": None}).get("duration_days")
    for field in ("duration_text", "strength"):
        with pytest.raises(ValueError):
            corrected_value(item, {"fact_type": "symptom", field: "не относится"})
        with pytest.raises(ValueError):
            corrected_value(item, {field: " "})


def test_api_changes_transfer_and_reprocessing(client, engine):
    upload(client, "Назначен сертралин 50 мг 1 табл. утром на 2 недели")
    work(engine)
    url = BASE + "/facts"
    (initial,) = client.get(url).json()["facts"]
    path = "/api/facts/" + initial["id"] + "/review"
    for field in ("strength", "duration_text"):
        payload = {"status": "corrected", "changes": {field: "X" * 129}}
        assert client.post(path, json=payload).status_code == 422
    body = {"status": "corrected", "changes": {"strength": "25 мг", "duration_text": "1 месяц", "dose": "2 таб."}}
    draft = dict(body, id=initial["id"], version=initial["version"])
    packet = client.post(url + "/export", json={"drafts": [draft]}).json()
    assert client.post(url + "/import", json=packet).json()["drafts"] == [draft]
    client.post(path, json=body).raise_for_status()
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    (saved,) = client.get(url).json()["facts"]
    assert saved["status"] == "corrected" and saved["version"] == initial["version"] + 1
    assert all(saved[key] == value for key, value in body["changes"].items())
    assert not saved.get("duration_days")
    clear = {"status": "corrected", "changes": {"duration_text": None, "strength": None}}
    client.post("/api/facts/" + saved["id"] + "/review", json=clear).raise_for_status()
    (updated,) = client.get(url).json()["facts"]
    assert not updated.get("duration_text") and not updated.get("strength")
    assert updated["dose"] == "2 таб."
