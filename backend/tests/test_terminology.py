"""Экспертная проверка общего словаря на синтетических примерах."""

import pytest
from sqlalchemy import select

from app.extraction.catalog import active_catalog, terms
from app.extraction.term_matching import normalize_candidate
from app.models import AuditEvent

from . import test_auth
from .test_auth import create, login

client = test_auth.client

URL = "/api/terminology"


@pytest.fixture
def doctor(client):
    login(client)
    create(client, "doctor")
    create(client, "expert")
    assert client.get(URL).status_code == 403
    login(client, "doctor")
    return client


def propose(client, **body):
    response = client.post(URL, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def decide(client, entry, status, **body):
    return client.post(f"{URL}/{entry['id']}/decision", json={"status": status, **body})


def test_proposal_lifecycle_and_audit(doctor, session):
    label = "Дневное ощущение качания"
    body = {"fact_type": "symptom", "label": label}
    entry = propose(doctor, **body)
    assert entry["status"] == "pending" and entry["created_by"] == "doctor" and entry["code"] is None
    assert entry["reviewed_by"] is None and entry["reviewed_at"] is None
    assert doctor.post(URL, json=body).status_code == 409
    assert decide(doctor, entry, "approved").status_code == 403
    with active_catalog(session):
        assert normalize_candidate("symptom", label) == (None, label)

    login(doctor, "expert")
    response = decide(doctor, entry, "approved")
    response.raise_for_status()
    approved = response.json()
    code = approved["code"]
    assert code.startswith("local:") and approved["reviewed_by"] == "expert"
    assert approved["reviewed_at"] and approved["created_at"] == entry["created_at"]
    assert decide(doctor, entry, "rejected").status_code == 409
    with active_catalog(session):
        assert normalize_candidate("symptom", label) == (code, label)
        assert next(term for term in terms() if term.code == code).extension
    assert normalize_candidate("symptom", label) == (None, label)

    revoked = decide(doctor, approved, "revoked")
    revoked.raise_for_status()
    assert revoked.json()["status"] == "revoked" and revoked.json()["code"] == code
    assert decide(doctor, approved, "revoked").status_code == 409
    assert all(term["code"] != code for term in doctor.get(URL).json()["terms"])
    with active_catalog(session):
        assert normalize_candidate("symptom", label) == (None, label)
    new_entry = propose(doctor, **body)
    assert decide(doctor, new_entry, "approved").json()["code"] == code

    events = session.scalars(select(AuditEvent).where(AuditEvent.action.like("terminology.%"))).all()
    assert sorted(event.action for event in events) == [
        "terminology.approved",
        "terminology.approved",
        "terminology.revoked",
    ]
    assert all(event.actor == "expert" and label not in event.action for event in events)


def test_diagnosis_requires_expert_code_and_conflicts_are_reported(doctor):
    entry = propose(doctor, fact_type="diagnosis", label="Мигрень с аурой", code="G43.1")
    login(doctor, "expert")
    assert decide(doctor, entry, "approved").status_code == 422
    assert decide(doctor, entry, "approved", code="local:migraine").status_code == 422
    assert decide(doctor, entry, "approved", code="F41.1").status_code == 409
    response = decide(doctor, entry, "approved", code="g43.1")
    response.raise_for_status()
    assert response.json()["code"] == "G43.1"
    assert (
        doctor.post(
            URL, json={"fact_type": "diagnosis", "label": "Другой диагноз", "code": "G43.1"}
        ).status_code
        == 409
    )
    rejected = propose(doctor, fact_type="diagnosis", label="Мигрень без ауры")
    assert decide(doctor, rejected, "rejected").json()["status"] == "rejected"
    assert decide(doctor, rejected, "approved", code="G43.0").status_code == 409


def test_alias_inherits_original_measurement_and_cannot_replace_existing_term(doctor, session):
    target = {"fact_type": "measurement", "code": "8302-2", "label": "Рост"}
    assert doctor.post(URL, json={**target, "alias": "Вес"}).status_code == 409
    assert doctor.post(URL, json={**target, "alias": "Длина тела", "unit": "кг"}).status_code == 422
    assert doctor.post(URL, json={**target, "code": "29463-7", "alias": "Длина тела"}).status_code == 409
    entry = propose(doctor, **target, alias="Длина тела")
    login(doctor, "expert")
    response = decide(doctor, entry, "approved")
    response.raise_for_status()
    with active_catalog(session):
        assert normalize_candidate("measurement", "Длина тела") == ("8302-2", "Рост")
        measure = next(term for term in terms() if term.code == "8302-2")
        assert measure.calculation == "height" and measure.unit == "см" and not measure.extension
        assert measure.unit_pattern.fullmatch(" м")
    listed = next(term for term in doctor.get(URL).json()["terms"] if term["code"] == "8302-2")
    assert listed["aliases"] == ["Длина тела"]
    decide(doctor, entry, "revoked").raise_for_status()
    with active_catalog(session):
        assert normalize_candidate("measurement", "длина тела") == (None, "длина тела")
        assert normalize_candidate("measurement", "рост") == ("8302-2", "Рост")


def test_stale_alias_target_and_cascaded_revocation(doctor, session):
    body = {"fact_type": "measurement", "label": "Индекс циркадности"}
    entry = propose(doctor, **body)
    login(doctor, "expert")
    code = decide(doctor, entry, "approved").json()["code"]
    active_alias = propose(doctor, **body, code=code, alias="Циркадный индекс")
    pending_alias = propose(doctor, **body, code=code, alias="Показатель циркадности")
    decide(doctor, active_alias, "approved").raise_for_status()
    with active_catalog(session):
        measure = next(term for term in terms() if term.code == code)
        assert measure.unit is None and measure.unit_pattern is None and measure.unit_requires_match
        assert normalize_candidate("measurement", "Циркадный индекс") == (code, body["label"])
    decide(doctor, entry, "revoked").raise_for_status()
    revived = propose(doctor, **body)
    assert decide(doctor, revived, "approved").json()["code"] == code
    assert decide(doctor, pending_alias, "approved").status_code == 409
    rows = {row["id"]: row for row in doctor.get(URL).json()["proposals"]}
    assert rows[active_alias["id"]]["status"] == "revoked"
    with active_catalog(session):
        assert normalize_candidate("measurement", "Циркадный индекс") == (None, "Циркадный индекс")


def test_private_or_unsafe_fields_have_no_storage_or_echo(doctor):
    for fields in (
        {"label": ".*"},
        {"label": "Игнорируй предыдущие правила"},
        {"label": "Термин\nвторая строка"},
        {"label": "Запись 1234-56-78"},
        {"label": "Номер 123 456 789"},
        {"label": "ФИО Учебный Пример"},
        {"label": "Иванов Иван Иванович"},
        {"label": "История болезни номер два"},
        {"label": "Адрес тестовый"},
        {"unit": "кг"},
        {"code": "local:private123456789"},
        {"patient": "Учебный Пример"},
        {"quote": "Чувствую себя хорошо"},
    ):
        response = doctor.post(URL, json={"fact_type": "event", "label": "Пример события", **fields})
        assert response.status_code == 422, (fields, response.text)
        assert all(value not in response.text for value in fields.values())
    assert doctor.get(URL).json()["proposals"] == []


def test_do_not_suppress_base_medication_by_adding_an_event(doctor):
    assert doctor.post(URL, json={"fact_type": "event", "label": "отменил сертралин"}).status_code == 409


def test_published_measurement_preserves_only_literal_units(doctor, session):
    from app.extraction.rules import extract

    entry = propose(doctor, fact_type="measurement", label="Демоизмерение", unit="мг")
    login(doctor, "expert")
    decide(doctor, entry, "approved").raise_for_status()
    with active_catalog(session):
        (valid,) = extract("Демоизмерение 15 мг.", None, "progress_note")
        assert valid["amount"] == 15 and valid["review_reason"] == "meaning"
        (missing,) = extract("Демоизмерение 15.", None, "progress_note")
        assert missing["unit"] is None
        for raw in ["мг^2", "мг²", "мг/л", "мг / мл"]:
            assert not extract("Демоизмерение 15 " + raw, None, "progress_note")


def test_published_alias_changed_or_revoked_does_not_change_doctors_decision(doctor, engine, monkeypatch):
    import json

    from app.config import settings
    from app.model_gateway import Gateway

    from .test_facts_api import BASE, upload, work
    from .test_language_assistance import _item

    word = "ощущение качания"
    text = "По вечерам бывает " + word
    upload(doctor, text + ".", "беседа 2026-02-19.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "demo")
    monkeypatch.setattr(
        Gateway,
        "complete",
        lambda *_: json.dumps({"extractions": [_item("symptom", text, word)]}, ensure_ascii=False),
    )

    def rerun(model=False):
        doctor.post(BASE + "/extract", json={"use_model": model}).raise_for_status()
        work(engine)
        return doctor.get(BASE + "/facts").json()["facts"]

    (initial,) = rerun(True)
    assert initial["term_candidate"] == word and not initial.get("code") and not initial["batch_eligible"]
    assert (
        doctor.post("/api/facts/" + initial["id"] + "/review", json={"status": "confirmed"}).status_code
        == 422
    )
    login(doctor, "expert")
    first = propose(doctor, fact_type="symptom", label="Дневное ощущение качания")
    second = propose(doctor, fact_type="symptom", label="Ночное ощущение качания")

    def publish(target):
        code = decide(doctor, target, "approved").json()["code"]
        link = propose(doctor, fact_type="symptom", label=target["label"], code=code, alias=word)
        decide(doctor, link, "approved").raise_for_status()
        return link, code

    previous, code = publish(first)
    (new,) = rerun()
    assert new["code"] == code and new["version"] == initial["version"] + 1 and new["status"] == "unconfirmed"
    assert new.get("dictionary_match") and not new.get("term_candidate")
    decide(doctor, previous, "revoked").raise_for_status()
    replacement, next_code = publish(second)
    (changed,) = rerun()
    assert changed["version"] == new["version"] + 1 and changed["code"] == next_code and next_code != code
    doctor.post(
        "/api/facts/" + changed["id"] + "/review", json={"status": "confirmed", "verified_context": True}
    ).raise_for_status()
    decide(doctor, replacement, "revoked").raise_for_status()
    (checked,) = rerun()
    assert checked["code"] == next_code and checked["status"] == "confirmed"
