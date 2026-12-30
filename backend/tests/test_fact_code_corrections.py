"""Проверка соответствия названия и кода в решениях по синтетической карте."""

import pytest

from app.models import TerminologyProposal

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
URL = BASE + "/facts"


@pytest.fixture
def fact(client, engine):
    upload(client, "Тревога.")
    work(engine)
    (item,) = client.get(URL).json()["facts"]
    assert item["code"] == "anxiety"
    return {"id": item["id"], "version": item["version"]}


def _draft(fact, changes):
    return {**fact, "status": "corrected", "changes": changes}


def _review(client, fact, changes):
    return client.post(
        f"/api/facts/{fact['id']}/review",
        json={"status": "corrected", "changes": changes},
    )


def _current(client):
    (item,) = client.get(URL).json()["facts"]
    return item


def test_code_only_changes_must_match_known_label(client, fact):
    for code in ("sleepiness", None):
        changes = {"code": code}
        assert _review(client, fact, changes).status_code == 422
        assert (
            client.post(
                URL + "/export", json={"drafts": [_draft(fact, changes)]}
            ).status_code
            == 422
        )
    assert _current(client)["id"] == fact["id"]
    _review(client, fact, {"code": None, "author": "patient"}).raise_for_status()
    assert _current(client)["code"] == "anxiety"


@pytest.mark.parametrize("code", [None, "local:observation"])
def test_free_text_does_not_inherit_the_previous_code(client, fact, code):
    changes = {"label": "Нестандартное описание ощущения"}
    if code:
        changes["code"] = code
    _review(client, fact, changes).raise_for_status()
    current = _current(client)
    assert current["label"] == changes["label"] and current.get("code") == code


@pytest.fixture
def alias(session):
    phrase = "Постоянное волнение"
    entry = TerminologyProposal(
        fact_type="symptom",
        label="Тревога",
        alias=phrase,
        code="anxiety",
        status="approved",
        created_by="эксперт",
    )
    session.add(entry)
    session.commit()
    return entry


def test_shared_and_individual_review_use_current_alias(client, fact, alias):
    phrase = alias.alias
    changes = {"label": phrase, "code": None}
    draft = _draft(fact, changes)
    package = (
        client.post(URL + "/export", json={"drafts": [draft]}).raise_for_status().json()
    )
    (saved,) = package["decisions"]
    assert saved["changes"] == {"label": phrase, "code": "anxiety"}
    bad = {"label": phrase, "code": "sleepiness"}
    invalid = _draft(fact, bad)
    for response in (
        client.post(URL + "/export", json={"drafts": [invalid]}),
        client.post(URL + "/import", json={**package, "decisions": [invalid]}),
        _review(client, fact, bad),
    ):
        assert response.status_code == 422
        assert "Код не соответствует названию" in response.json()["detail"]
        assert phrase not in response.text
    invalid_date = _review(client, fact, {"date": "текст из карты"})
    assert invalid_date.status_code == 422
    assert "текст из карты" not in invalid_date.text
    assert "Код не соответствует названию" not in invalid_date.text
    imported = client.post(URL + "/import", json=package).raise_for_status().json()
    (proposal,) = imported["drafts"]
    _review(client, fact, proposal["changes"]).raise_for_status()
    current = _current(client)
    assert current["label"] == phrase and current["code"] == "anxiety"
    assert client.post(URL + "/import", json=package).json() == {
        "drafts": [],
        "unchanged": 1,
    }


def test_transferred_alias_cannot_silently_change_codes(client, fact, alias, session):
    draft = _draft(fact, {"label": alias.alias})
    package = (
        client.post(URL + "/export", json={"drafts": [draft]}).raise_for_status().json()
    )
    alias.status = "revoked"
    session.add(
        TerminologyProposal(
            fact_type="symptom",
            label="Тремор",
            alias=alias.alias,
            code="tremor",
            status="approved",
            created_by="эксперт",
        )
    )
    session.commit()
    assert client.post(URL + "/import", json=package).status_code == 422
    assert _review(client, fact, package["decisions"][0]["changes"]).status_code == 422
    assert _current(client)["id"] == fact["id"]
