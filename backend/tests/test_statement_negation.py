"""Отрицание в вымышленных записях осмотра, включая переносы в исходном тексте."""

import pytest

from app.extraction.rules import extract

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client


def _facts(text):
    return extract(text, None, "psychiatric_exam")


@pytest.mark.parametrize(
    "sentence",
    [
        "Суицидальные мысли не высказывает",
        "Суицидальные мысли на момент осмотра не высказывает",
        "Суицидальные мысли на момент осмотра\nне высказывает",
        "Суицидальные мысли на момент осмотра  \r\n  не высказывает",
        "Суицидальные мысли при осмотре не\nвысказывала",
        "На момент беседы не высказывал суицидальных мыслей",
    ],
)
def test_absence_of_report_is_not_a_positive_finding(sentence):
    text = "Осмотр. " + sentence + ". Тремор сохраняется."
    report, next_fact = _facts(text)
    assert report["code"] == "suicidal_ideation" and report["negated"]
    assert report["quality_issue"] == "denial" and report["review_reason"] == "meaning"
    assert text[report["start"] : report["end"]] == sentence
    assert next_fact["code"] == "tremor" and not next_fact["negated"]
    assert text[next_fact["start"] : next_fact["end"]] == "Тремор сохраняется"


@pytest.mark.parametrize(
    "gap", ["на момент осмотра ", "в ходе беседы\n", "при поступлении "]
)
def test_denial_applies_to_the_list_and_stops_before_a_new_predicate(gap):
    text = f"Тревогу и суицидальные мысли {gap}отрицает, бессонница сохраняется."
    assert [(f["code"], f["negated"]) for f in _facts(text)] == [
        ("anxiety", True),
        ("suicidal_ideation", True),
        ("insomnia", False),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Суицидальные мысли.\nНе высказывает.",
        "Суицидальные мысли\n\nНе высказывает.",
        "Суицидальные мысли\nМать: не высказывает.",
        "Суицидальные мысли возникали\nНе высказывает.",
        "Суицидальные мысли на момент осмотра высказывает.",
    ],
)
def test_no_denial_across_a_separate_statement(text):
    (fact,) = _facts(text)
    assert not fact["negated"]
    assert "\n" not in text[fact["start"] : fact["end"]]


@pytest.mark.parametrize(
    "text",
    [
        "На фоне лечения без отрицательной динамики, улучшился сон, редукция тревоги",
        "Отрицательная динамика тревоги",
        "Без заметного эффекта, усилилась утренняя тревога",
    ],
)
def test_negation_does_not_cross_a_predicate_or_start_at_an_adjective(text):
    (fact,) = _facts(text)
    assert fact["code"] == "anxiety" and not fact["negated"]


@pytest.mark.parametrize("text", ["Не отрицает тревогу", "Тревогу не отрицает"])
def test_double_negative_requires_review(text):
    (fact,) = _facts(text)
    assert not fact["negated"] and fact["review_reason"] == "meaning"
    assert fact["quality_issue"] == "denial"


def test_split_report_requires_explicit_review_in_chart(client, engine):
    upload(
        client,
        "Суицидальные мысли на момент осмотра\nне высказывает. Тремор сохраняется.",
    )
    work(engine)
    facts = client.get(BASE + "/facts").raise_for_status().json()["facts"]
    fact = next(f for f in facts if f["code"] == "suicidal_ideation")
    assert fact["negated"] and not fact["batch_eligible"]
    assert fact["review_reason"] == "meaning" and fact["quality_issue"] == "denial"
    evidence = " ".join(s["quote"] for s in fact["sources"])
    assert "не высказывает" in evidence and "Тремор" not in evidence
    path = f"/api/facts/{fact['id']}/review"
    assert client.post(path, json={"status": "confirmed"}).status_code == 422
    client.post(
        path, json={"status": "confirmed", "verified_context": True}
    ).raise_for_status()
