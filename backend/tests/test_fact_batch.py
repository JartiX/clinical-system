"""Массовая проверка и обмен предложениями через HTTP на вымышленных картах."""

import json

import pytest
from sqlalchemy import select

from app.models import Account, Fact

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client

URL = BASE + "/facts"


@pytest.fixture
def facts(client, engine):
    upload(client, "Бессонница. Тревога. Тремора нет.")
    work(engine)
    items = client.get(URL).json()["facts"]
    safe = [item for item in items if item["batch_eligible"]]
    assert len(safe) == 2
    return [{"id": item["id"], "version": item["version"]} for item in safe]


def test_batch_accept(client, facts):
    payload = {"facts": facts}
    assert client.post(URL + "/accept", json={"facts": facts * 2}).status_code == 422
    assert client.post(URL + "/accept", json=payload, headers={"X-User-Id": "old"}).status_code == 401
    assert not client.get(URL + "?verified_only=true").json()["facts"]
    assert client.post(URL + "/accept", json=payload).json() == {"accepted": 2}
    assert client.post(URL + "/accept", json=payload).status_code == 409
    items = client.get(URL + "?verified_only=true").json()["facts"]
    assert len(items) == 2
    assert all(f["reviewer"] == "врач" and f["version"] == 2 and not f["batch_eligible"] for f in items)
    assert (
        client.post(URL + "/accept", json={"facts": [{"id": items[0]["id"], "version": 2}]}).status_code
        == 409
    )


def test_recheck_under_lock(client, engine, facts):
    items = client.get(URL).json()["facts"]
    negated = next(item for item in items if item["negated"])
    upload(client, "Бессонница.", code="Other")
    work(engine)
    other = client.get("/api/patients/Other/facts").json()["facts"][0]
    for invalid in [negated, other, {**facts[1], "version": 17}]:
        body = {"facts": [facts[0], {"id": invalid["id"], "version": invalid["version"]}]}
        assert client.post(URL + "/accept", json=body).status_code == 409
    upload(client, "Бессонницы нет.", name="беседа 2025-03-10.txt")
    assert client.post(URL + "/accept", json={"facts": facts}).status_code == 409
    work(engine)
    view = client.get(URL).json()
    assert view["conflicts"]
    assert client.post(URL + "/accept", json={"facts": facts}).status_code == 409
    assert all(f["status"] == "unconfirmed" for f in client.get(URL).json()["facts"])


@pytest.mark.parametrize(
    "flag",
    [
        {"source_method": "model"},
        {"review_reason": "meaning"},
        {"uncertain": True},
        {"derived": True},
    ],
)
def test_flag_added_after_preview(client, facts, session, flag):
    item = session.get(Fact, facts[1]["id"])
    item.value = item.value | flag
    session.commit()
    assert client.post(URL + "/accept", json={"facts": facts}).status_code == 409
    assert not client.get(URL + "?verified_only=true").json()["facts"]


def test_transfer(client, facts, engine):
    draft = {**facts[0], "status": "corrected", "changes": {"label": "Новая формулировка"}}
    review = {"status": "rejected", "note": "Приватная пометка"}
    client.post(f"/api/facts/{facts[1]['id']}/review", json=review).raise_for_status()
    package = client.post(URL + "/export", json={"drafts": [draft]}).json()
    text = json.dumps(package, ensure_ascii=False)
    assert not any(key in text for key in ["Приватная", "врач", "Бессонница", "Тревога", "quote", "reviewer"])
    assert len(package["decisions"]) == 2
    assert client.post(URL + "/import", json=package).json() == {"drafts": [draft], "unchanged": 1}
    assert not client.get(URL + "?verified_only=true").json()["facts"]
    upload(client, "Тревога.", code="Other")
    work(engine)
    assert client.post("/api/patients/Other/facts/import", json=package).status_code == 409
    for bad in [{"reviewer": "автор"}, {"changes": {"source_method": "manual"}}, {"changes": {"label": ""}}]:
        broken = package | {"decisions": [draft | bad]}
        assert client.post(URL + "/import", json=broken).status_code == 422
    client.post(URL + "/accept", json={"facts": facts[:1]}).raise_for_status()
    assert client.post(URL + "/import", json=package).status_code == 409


def test_access(client, session, facts):
    user = session.scalar(select(Account))
    user.role = "admin"
    session.commit()
    for path, body in [("accept", {"facts": facts}), ("export", {}), ("import", {})]:
        assert client.post(URL + "/" + path, json=body).status_code == 403


def test_rollback_after_first_write(client, facts, monkeypatch):
    from app.facts import batch

    original = batch.review_fact

    def fail_second(db, fact_id, decision):
        if str(fact_id) == facts[1]["id"]:
            raise batch.StaleFact("Вторая запись устарела")
        return original(db, fact_id, decision)

    monkeypatch.setattr(batch, "review_fact", fail_second)
    assert client.post(URL + "/accept", json={"facts": facts}).status_code == 409
    assert len(client.get(f"/api/facts/{facts[0]['id']}/versions").json()) == 1
    assert not client.get(URL + "?verified_only=true").json()["facts"]


def test_transfer_only_modified_fields(client, facts):
    ref = facts[0]
    saved = next(item for item in client.get(URL).json()["facts"] if item["id"] == ref["id"])
    body = {"status": "corrected", "changes": {"label": saved["label"], "author": "informant"}}
    client.post(f"/api/facts/{ref['id']}/review", json=body).raise_for_status()
    package = client.post(URL + "/export", json={}).json()
    assert package["decisions"] == [{**ref, "status": "corrected", "changes": {"author": "informant"}}]
    assert client.post(URL + "/import", json=package).json() == {"drafts": [], "unchanged": 1}


def test_review_changes_only_with_a_meaningful_decision(client, facts):
    path = f"/api/facts/{facts[0]['id']}/review"
    approved = client.post(path, json={"status": "confirmed"}).raise_for_status().json()
    path = f"/api/facts/{approved['id']}/review"
    assert client.post(path, json={"status": "confirmed", "note": "Ещё раз"}).status_code == 409
    fact = next(f for f in client.get(URL).json()["facts"] if f["id"] == approved["id"])
    assert (
        client.post(path, json={"status": "corrected", "changes": {"label": fact["label"]}}).status_code
        == 422
    )
    assert (
        client.post(
            URL + "/export", json={"drafts": [{**approved, "status": "confirmed", "changes": {}}]}
        ).status_code
        == 409
    )
    changed = (
        client.post(path, json={"status": "corrected", "changes": {"author": "informant"}})
        .raise_for_status()
        .json()
    )
    assert client.post(f"/api/facts/{changed['id']}/review", json={"status": "confirmed"}).status_code == 409
    assert len(client.get(f"/api/facts/{changed['id']}/versions").json()) == 3


@pytest.mark.parametrize(
    "precision,first,second",
    [
        ("month", "2026-03-01", "2026-04-01"),
        ("year", "2025-01-01", "2026-01-01"),
    ],
)
def test_export_preserves_date_precision_when_unchanged(client, facts, precision, first, second):
    saved = (
        client.post(
            f"/api/facts/{facts[0]['id']}/review",
            json={"status": "corrected", "changes": {"date": first, "precision": precision}},
        )
        .raise_for_status()
        .json()
    )
    changes = {"date": second, "precision": precision}
    draft = {**saved, "status": "corrected", "changes": changes}
    package = client.post(URL + "/export", json={"drafts": [draft]}).raise_for_status().json()
    assert package["decisions"] == [draft]
    assert client.post(URL + "/import", json=package).json() == {"drafts": [draft], "unchanged": 0}
    client.post(
        f"/api/facts/{saved['id']}/review", json={"status": "corrected", "changes": changes}
    ).raise_for_status()
    assert client.post(URL + "/export", json={}).json()["decisions"] == [draft]
    assert client.post(URL + "/import", json=package).json() == {"drafts": [], "unchanged": 1}


@pytest.mark.parametrize("precision", ["day", "month", "year"])
def test_legacy_export_omitted_unchanged_date_precision(client, facts, precision):
    first = {"date": "2025-01-01", "precision": precision}
    decision = {"status": "corrected", "changes": first}
    saved = client.post(f"/api/facts/{facts[0]['id']}/review", json=decision).raise_for_status().json()
    path = f"/api/facts/{saved['id']}/review"
    decision["changes"] = {"date": "2026-01-01", "precision": precision}
    client.post(path, json=decision).raise_for_status()
    package = client.post(URL + "/export", json={}).json()
    fields = package["decisions"][0]["changes"]
    assert fields.pop("precision") == precision
    assert client.post(URL + "/import", json=package).json() == {"drafts": [], "unchanged": 1}
    fields["precision"] = "approximate"
    assert client.post(URL + "/import", json=package).status_code == 409


def test_reverted_date_does_not_change_its_source(client, session, facts):
    ref = facts[0]
    item = session.get(Fact, ref["id"])
    item.value = {**item.value, "date_origin": "document", "date_approximate": True}
    session.commit()
    changes = {"author": "informant", "date": item.value["date"], "precision": item.value["precision"]}
    saved = (
        client.post(f"/api/facts/{ref['id']}/review", json={"status": "corrected", "changes": changes})
        .raise_for_status()
        .json()
    )
    after = session.get(Fact, saved["id"]).value
    assert after["date_origin"] == "document" and after["date_approximate"]
    package = client.post(URL + "/export", json={}).json()
    assert package["decisions"][0]["changes"] == {"author": "informant"}
