"""Проверка связных цитат на вымышленных ответах без сетевого доступа."""

import json
from datetime import date
from types import SimpleNamespace

import pytest

from app.extraction.model import model_candidates
from app.extraction.rules import extract


def _read(
    text,
    assertion=None,
    *,
    quote=None,
    kind="medication",
    doc_type="interview_transcript",
    **attrs,
):
    fields = {"author": "patient", "subject": "patient"}
    if kind == "medication":
        fields.update(label="Сертралин", intent="actual", action="taking")
    else:
        fields.update(label="Тремор")
    if assertion is not None:
        fields["assertion"] = assertion
    fields.update(attrs)
    hit = {kind: quote or text, f"{kind}_attributes": fields}
    doc = SimpleNamespace(text=text, doc_type=doc_type, doc_date=date(2025, 6, 25), data_class="synthetic")
    gateway = SimpleNamespace(
        data_class="synthetic",
        complete=lambda prompt: json.dumps({"extractions": [hit]}, ensure_ascii=False),
    )
    return model_candidates(doc, gateway)


def test_dose_and_frequency_come_from_answer():
    quote = "Врач: Сертралин 50 мг принимаете?\nПациент: Да, по двадцать пять миллиграммов утром"
    text = "Начало. " + quote + "."
    assert extract(text, None, "interview_transcript") == []
    (item,), discarded = _read(
        text,
        "Да, по двадцать пять миллиграммов утром",
        quote=quote,
        dose="двадцать пять миллиграммов",
        frequency="утром",
    )
    assert discarded == 0
    assert text[item["start"] : item["end"]] == quote
    assert text[item["_assertion_start"] : item["end"]] == "Да, по двадцать пять миллиграммов утром"
    assert item["dose"] == "25 мг" and item["frequency"] == "утром"
    assert item["review_reason"] == "meaning" and item["source_method"] == "model"
    assert item["author"] == "patient" and item["action"] == "taking"


@pytest.mark.parametrize("heading", ["ЭКГ матери:", "Пример заполнения ЭКГ:", "ЭКГ отца:"])
def test_cannot_trim_foreign_study_header(heading):
    result = _read(
        heading + "\nЧСС 80 уд/мин",
        kind="measurement",
        quote="ЧСС 80 уд/мин",
        label="ЧСС",
        amount=80,
        unit="уд/мин",
    )
    assert result == ([], 1)


def test_stop_date_uses_first_date_as_anchor_only():
    reply = "Через два дня я его забросил из-за тошноты"
    text = "Пациент: 01.06.2025 мне выписали сертралин. " + reply
    assert [
        item["action"]
        for item in extract(text, None, "interview_transcript")
        if item["fact_type"] == "medication"
    ] == ["prescribed"]
    (item,), _ = _read(text, reply, action="stop", reason="тошноты", date="2025-06-03")
    assert item["date"] == "2025-06-03" and item["date_origin"] == "text"
    assert item["review_reason"] == "meaning" and "_enrich_start" not in item
    assert _read(text, reply, action="stop", date="2025-06-01") == ([], 1)
    assert _read(text, reply, action="stop", date="2025-06-27") == ([], 1)
    assert _read(text, reply, action="taking") == ([], 1)


def test_speaker_and_negation_in_replies():
    text = "Врач: Сертралин принимаете? Мать: Пациент его не пьёт"
    attrs = {"author": "informant", "action": "not_taking", "negated": True}
    (item,), _ = _read(text, "Пациент его не пьёт", **attrs)
    assert item["author"] == "informant" and item["negated"] and item["review_reason"] == "meaning"
    assert _read(text, "Пациент его не пьёт", author="patient", action="not_taking", negated=True) == ([], 1)
    assert _read(text.replace("Пациент его не пьёт", "Я не пью"), "Я не пью", **attrs) == ([], 1)
    (item,), _ = _read("Врач: Тремор был? Пациент: Нет", "Нет", kind="symptom", negated=True)
    assert item["review_reason"] == "meaning" and item["negated"]
    assert _read("Врач: Тремор был? Пациент: Нет", "Нет", kind="symptom") == ([], 1)


def test_uncertain_reply_and_frequency_enrichment():
    text = "Врач: Сертралин принимаете? Пациент: Кажется, принимаю"
    assert _read(text, "Кажется, принимаю") == ([], 1)
    (item,), _ = _read(text, "Кажется, принимаю", uncertain=True)
    assert item["uncertain"] and item["review_reason"] == "meaning"
    text = "Каждое утро я принимаю сертралин"
    (local,) = extract(text, None, "interview_transcript")
    assert "frequency" not in local
    (item,), _ = _read(text, frequency="Каждое утро")
    assert item["_enrich_start"] == local["start"] and item["review_reason"] == "meaning"
    assert item["frequency"] == "каждое утро"
    assert _read(text, frequency="утро") == ([], 1)


def test_unmarked_transcript_and_colloquial_dose():
    text = "Сертралин принимаете? Только по половине таблетки вечером."
    (item,), discarded = _read(text, dose="половине таблетки", frequency="вечером")
    assert discarded == 0 and item["dose"] == "0,5 таб."
    assert item["author"] == "patient" and item["review_reason"] == "meaning"
    assert _read(text, dose="половине таблетки", doc_type="progress_note") == ([], 1)
    assert _read(text, dose="половине таблетки", doc_type="informant_record") == ([], 1)


@pytest.mark.parametrize(
    "topic,reply,attrs",
    [
        ("Сертралин или дулоксетин принимаете?", "Да", {}),
        ("Сертралин назначили?", "Да", {}),
        ("Сертралин не принимаете?", "Да", {}),
        ("Сертралин принимаете?", "Не помню", {}),
        ("Сертралин принимаете?", "Если станет плохо, принимаю", {}),
        ("Сертралин принимаете?", "Я не пью", {}),
        ("Сертралин принимаете?", "Да", {"action": "not_taking", "negated": True}),
        ("Сертралин принимаете?", "Мать принимает", {}),
        ("Сертралин принимаете?", "Дулоксетин принимаю", {}),
        ("Сертралин принимаете?", "Да, 150 мг", {"dose": "50 мг"}),
        ("Сертралин 50 мг принимаете?", "Да, 25 мг", {"dose": "50 мг"}),
        ("Сертралин утром принимаете?", "Да, вечером", {"frequency": "утром"}),
        ("Сертралин 01.06.2025 принимали?", "Да", {"date": "2025-06-01"}),
        ("Сертралин принимаете?", "Да", {"code": "N06AB05"}),
        ("Сертралин принимаете?", "Да", {"label": "Дулоксетин"}),
        ("Сертралин принимаете?", "Я его купил", {}),
        ("Сертралин маме выписали?", "Да, принимает", {}),
        ("Сертралин принимаете?", "Да. Но это было давно", {}),
        ("Сертралин принимаете?", "Да", {"author": "clinician"}),
    ],
)
def test_unsupported_links(topic, reply, attrs):
    assert _read(f"Врач: {topic} Пациент: {reply}", reply, **attrs) == ([], 1)


def test_cannot_trim_context_or_repeat_evidence():
    quote = "Сертралин принимаете? Пациент: Да"
    assert _read(quote + ", но только если плохо", "Да", quote=quote) == ([], 1)
    assert _read(quote + ". " + quote, "Да", quote=quote) == ([], 1)
    assert _read("Дулоксетин или " + quote, "Да", quote=quote) == ([], 1)
    assert _read(quote, "а") == ([], 1)


def test_missing_action_and_unseen_conditional_paraphrase():
    assert _read("Пациент: Сертралин 25 мг утром", dose="25 мг", frequency="утром") == ([], 1)
    attrs = {"kind": "symptom", "label": "Бессонница", "quote": "плохо сплю"}
    text = "Если ночью плохо сплю, то разбит с утра."
    assert _read(text, **attrs) == ([], 1)
    (item,), _ = _read(text, **attrs, uncertain=True)
    assert item["uncertain"] and item["review_reason"] == "meaning"
    assert text[item["start"] : item["end"]] == text.rstrip(".")
    assert _read("Если не говорю, что плохо сплю, то всё хорошо.", **attrs, uncertain=True) == ([], 1)
    assert _read("Я плохо сплю по ночам?", **attrs) == ([], 1)


def test_repeated_name_in_a_complete_negative_reply():
    question = "Врач: Сертралин принимаете?\nПациент: "
    reply = "Я не принимаю сертралин"
    (item,), discarded = _read(
        question + reply, reply, action="not_taking", negation_scope="denied", negated=True
    )
    assert item["negated"] and item["action"] == "not_taking" and discarded == 0
    for other in ("Я не принимаю дулоксетин", "Я не принимаю сертралин и дулоксетин"):
        assert _read(question + other, other, action="not_taking", negation_scope="denied", negated=True) == (
            [],
            1,
        )
