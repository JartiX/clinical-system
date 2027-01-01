"""Повторное сохранение решения в вымышленной карте."""

from uuid import uuid4

from sqlalchemy import select

from app.models import HypothesisRevision, IngestionRun

from . import test_hypotheses
from .test_hypotheses import BOARD, _load

client = test_hypotheses.client
decision = test_hypotheses.decision


def test_unchanged_revision_preserves_history_and_checks_version(client, session, decision):
    body = {**decision, "pro": decision["pro"] + decision["contra"], "contra": []}
    original = client.post(BOARD, json=body).json()
    path = BOARD + "/" + original["id"]
    repeat = {**body, "version": 1, "title": f" {body['title']} ", "pro": body["pro"][::-1]}
    repeat.pop("origin")
    assert client.put(path, json=repeat).json() == original
    export = client.post(BOARD + "/export").json()
    export["hypotheses"][0]["pro"].reverse()
    assert client.post(BOARD + "/import", json=export).json() == {"drafts": [], "unchanged": 1}
    assert client.get(BOARD).json() == [original]
    assert len(session.scalars(select(IngestionRun).where(IngestionRun.kind == "hypothesis")).all()) == 1
    assert client.put(path, json={**repeat, "origin": "clinician"}).status_code == 422
    changed = {**decision, "version": 1}
    assert client.put(path, json=changed).json()["version"] == 2
    assert client.put(path, json=changed).status_code == 409
    assert client.put(path, json={**changed, "version": 2}).json()["version"] == 2


def test_repeat_rechecks_edition_and_fact(client, session, tmp_path, decision):
    request = BOARD + "?request_id=" + str(uuid4())
    original = client.post(request, json=decision).json()
    path = BOARD + "/" + original["id"]
    assert client.post(request, json=decision).json() == original
    _load(session, tmp_path, "2")
    assert client.post(request, json=decision).status_code == 409
    assert client.put(path, json={**decision, "version": 1}).status_code == 409
    assert client.get(BOARD).json()[0]["stale_guideline_ids"] == decision["guideline_ids"]
    client.post(f"/api/facts/{decision['pro'][0]}/review", json={"status": "rejected"}).raise_for_status()
    assert client.put(path, json={**decision, "version": 1}).status_code == 409
    assert client.get(BOARD).json()[0]["stale_fact_ids"] == decision["pro"]


def test_changed_source_snapshot_requires_replacing_reference(client, session, decision):
    original = client.post(BOARD, json=decision).json()
    path = BOARD + "/" + original["id"]
    revision = session.scalars(select(HypothesisRevision)).one()
    key = decision["contra"][0]
    revision.source_ids = {**revision.source_ids, key: [str(uuid4())]}
    session.commit()
    assert client.get(BOARD).json()[0]["stale_fact_ids"] == [key]
    body = {**decision, "version": 1}
    assert client.put(path, json=body).status_code == 409
    assert client.put(path, json={**body, "description": "Уточнение"}).status_code == 409
    fixed = client.put(path, json={**body, "contra": []}).json()
    assert fixed["version"] == 2 and not fixed["needs_review"]


def test_suggestion_picker_explains_ineligible_evidence_without_losing_manual_review(client, session, decision):
    from app.models import Fact

    path = BOARD.removesuffix("/hypotheses") + "/facts"
    before = {item["id"]: item for item in client.get(path).json()["facts"]}
    fid = decision["pro"][0]
    assert not before[fid].get("model_limit_reason")
    fact = session.get(Fact, fid)
    fact.code = "unknown-test-code"
    fact.value = {**fact.value, "code": fact.code}
    session.commit()
    after = {item["id"]: item for item in client.get(path).json()["facts"]}
    assert "справочника" in after[fid]["model_limit_reason"]
    assert client.post(BOARD, json=decision).status_code == 200
    request = {"fact_ids": [fid], "guideline_ids": decision["guideline_ids"]}
    assert client.post(BOARD + "/suggest", json=request).status_code == 422
    fact.value = {**fact.value, "subject": "other"}
    session.commit()
    assert client.post(BOARD, json=decision).status_code == 409
    assert client.post(BOARD + "/suggest", json=request).status_code == 409
