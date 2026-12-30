"""Решения по подсказке и проверка факта при повторном разборе одной цитаты."""

import uuid

import pytest

from app.models import TerminologyProposal

from . import test_assistant_workflows as flow
from .test_facts_api import BASE, upload, work

client = flow.client
model = flow.model
HINTS = flow.HINTS
QUOTE = "Сын по ночам ходит по комнате"
TEXT = "Отец: " + QUOTE + "."


def _decision(client, hint, action):
    return client.post(HINTS + "/" + hint["id"], json={"decision": action, "revision": hint["revision"]})


def _full(client, engine):
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    view = client.get(BASE + "/facts").raise_for_status().json()
    assert not view["failed"] and not view["model_failed"]
    return view["facts"]


@pytest.fixture
def context(client, engine, model):
    upload(client, TEXT, "беседа 2025-03-05.txt")
    work(engine)
    model.response["extractions"] = [{
        "event": QUOTE,
        "event_attributes": {
            "label": "ходит по комнате", "new_term": "ходит по комнате",
            "author": "informant", "subject": "unclear", "frequency": "по ночам",
            "negation_scope": "affirmed", "negated": False,
        },
    }]
    assert flow._submit(client, TEXT, QUOTE)["count"] == 1
    (hint,) = client.get(HINTS).json()["hints"]
    assert hint["kind"] == "context" and hint["action"] == "patient"
    return hint


def test_other_blocks_repeat_until_restored(client, engine, context):
    _decision(client, context, "other").raise_for_status()
    assert not flow._submit(client, TEXT, QUOTE)["count"]
    assert not _full(client, engine)
    assert not client.get(HINTS).json()["pending"]
    _decision(client, context, "restore").raise_for_status()
    (restored,) = client.get(HINTS).json()["hints"]
    assert restored["id"] == context["id"]
    (fact,) = _full(client, engine)
    assert fact["review_reason"] == "subject" and fact["status"] == "unconfirmed"


def test_repeated_context_keeps_checked_subject_and_both_quotes(client, engine, model):
    phrase = "Постоянно волнуется"
    text = "Пациент: У мамы бессонница. " + phrase + "."
    upload(client, text, "беседа 2025-03-05.txt")
    work(engine)
    model.response["extractions"] = [flow._symptom(phrase, "Тревога")]
    assert flow._submit(client, text, phrase)["count"] == 1
    (hint,) = client.get(HINTS).json()["hints"]
    fact_id = _decision(client, hint, "patient").raise_for_status().json()["fact_id"]
    (current,) = _full(client, engine)
    assert current["id"] == fact_id and current["subject"] == "patient"
    assert len(current["sources"]) == 2 and not client.get(HINTS).json()["pending"]


def test_patient_choice_survives_review_and_distinct_proposal_survives_new_version(client, engine, model, context):
    fact_id = _decision(client, context, "patient").raise_for_status().json()["fact_id"]
    assert not flow._submit(client, TEXT, QUOTE)["count"]
    (first,) = _full(client, engine)
    assert first["id"] == fact_id and first["subject"] == "patient"
    accepted = client.post(
        f"/api/facts/{fact_id}/review", json={"status": "confirmed", "verified_context": True}
    ).raise_for_status().json()
    (again,) = _full(client, engine)
    assert again["id"] == accepted["id"] and not client.get(HINTS).json()["pending"]
    model.response["extractions"][0]["event_attributes"].update(uncertain=True)
    (unchanged,) = _full(client, engine)
    assert unchanged["id"] == accepted["id"]
    (prior_hint,) = client.get(HINTS).json()["hints"]
    assert prior_hint["fact_id"] == accepted["id"]
    updated = client.post(
        f"/api/facts/{accepted['id']}/review", json={"status": "corrected", "changes": {"frequency": "ночью"}}
    ).raise_for_status().json()
    (current,) = client.get(HINTS).json()["hints"]
    assert current["id"] == prior_hint["id"] and current["fact_id"] == updated["id"]
    assert _decision(client, prior_hint, "dismiss").status_code == 409
    _decision(client, current, "dismiss").raise_for_status()


@pytest.mark.parametrize("unit, expected_code", [("г", None), ("мг", "demo")])
def test_confirming_hint_obeys_dictionary_unit(client, engine, session, model, unit, expected_code):
    quote = "Демоизмерение 15 мг"
    upload(client, quote + ".", "беседа 2025-03-05.txt")
    work(engine)
    model.response["extractions"] = [{
        "measurement": quote,
        "measurement_attributes": {
            "label": "Демоизмерение", "new_term": "Демоизмерение", "author": "patient",
            "subject": "patient", "amount": 15, "unit": "мг", "negation_scope": "affirmed", "negated": False,
        },
    }]
    assert flow._submit(client, quote + ".", quote)["count"] == 1
    (before,) = client.get(HINTS).json()["hints"]
    session.add(TerminologyProposal(
        id=uuid.uuid4(), fact_type="measurement", label="Демоизмерение", code="demo",
        unit=unit, status="approved", created_by="эксперт",
    ))
    session.commit()
    assert _decision(client, before, "add").status_code == 409
    (current,) = client.get(HINTS).json()["hints"]
    assert current["catalog_state"] == ("recognized" if expected_code else "unit")
    fact_id = _decision(client, current, "manual").raise_for_status().json()["fact_id"]
    result = client.post(
        f"/api/facts/{fact_id}/review", json={"status": "confirmed", "verified_context": True}
    ).raise_for_status().json()
    (confirmed,) = client.get(BASE + "/facts").json()["facts"]
    assert confirmed["id"] == result["id"] and confirmed["status"] == "confirmed"
    assert confirmed.get("code") == expected_code and confirmed["unit"] == "мг" and confirmed["amount"] == 15
