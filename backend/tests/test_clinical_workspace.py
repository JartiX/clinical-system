"""Испытания рабочего места на переходах между редакциями, документами и решениями."""

import json
from uuid import uuid4

from sqlalchemy import select

from app.hypotheses.import_guidelines import seed_guidelines
from app.models import Account

from . import test_hypotheses
from .test_guideline_pdf import _pdf
from .test_hypotheses import BOARD, LIBRARY, _doc

client = test_hypotheses.client
decision = test_hypotheses.decision


def test_retry_creating_same_draft_after_lost_response(client, decision):
    path = BOARD + "?request_id=" + str(uuid4())
    first = client.post(path, json=decision).json()
    retry = client.post(path, json=decision).json()
    assert first["id"] == retry["id"] and retry["version"] == 1
    assert len(client.get(BOARD).json()) == 1
    assert client.post(path, json={**decision, "title": "Изменение"}).status_code == 409


def _expert(session):
    user = session.scalar(select(Account).where(Account.login == "врач"))
    user.role = "expert"
    session.commit()


def test_expert_approval_and_revision_conflict(client, session, tmp_path):
    payload = {"file": ("KR789.json", json.dumps(_doc()).encode())}
    assert client.post(LIBRARY + "/preview", files=payload).status_code == 403
    _expert(session)
    first = client.post(LIBRARY + "/preview", files=payload).json()
    assert first["previous"] is None
    assert client.get(LIBRARY).json() == []
    for value in (False, "true", 1):
        assert client.post(LIBRARY + "/import", json={**first, "verified": value}).status_code == 422
    publish = {**first, "verified": True}
    assert client.post(LIBRARY + "/import", json=publish).json() == {"changed": True, "count": 1}
    assert client.post(LIBRARY + "/import", json=publish).status_code == 409
    repeat = client.post(LIBRARY + "/preview", files=payload).json()
    assert client.post(LIBRARY + "/import", json={**repeat, "verified": True}).json()["changed"] is False
    (tmp_path / "KR789.json").write_text(json.dumps(_doc("прошлая")), encoding="utf-8")
    assert seed_guidelines(session, tmp_path) == 0
    assert client.get(LIBRARY).json()[0]["version"] == "1"


def test_expert_pdf_is_preview_only(client, session):
    _expert(session)
    form = {"guideline_code": "KR789", "title": "Учебная редакция", "version": "2026"}
    for raw in (b"bad", _pdf("1. Оглавление"), _pdf("")):
        assert client.post(LIBRARY + "/preview", files={"file": ("study.pdf", raw)}, data=form).status_code == 422
    raw = _pdf("1. Раздел\nРекомендовано проверить текст. УУР B, УДД 2.\nКомментарий: Пример.")
    result = client.post(LIBRARY + "/preview", files={"file": ("study.pdf", raw)}, data=form)
    result.raise_for_status()
    preview = result.json()
    assert preview["document"]["items"][0]["comment"] == "Пример."
    assert not client.get(LIBRARY).json()
    client.post(LIBRARY + "/import", json={**preview, "verified": True}).raise_for_status()
    assert client.get(LIBRARY).json()[0]["text"] == "Рекомендовано проверить текст."


def test_handover_creates_proposals_only_and_guards_versions(client, decision):
    original = client.post(BOARD, json=decision).json()
    bundle = client.post(BOARD + "/export").json()
    (item,) = bundle["hypotheses"]
    assert item["id"] == original["id"]
    assert not {"author", "history", "sources"}.intersection(item)
    assert client.post(BOARD + "/import", json=bundle).json() == {"unchanged": 1, "drafts": []}
    item.update(title="Исправленный вопрос")
    assert client.post(BOARD + "/import", json=bundle).json() == {"unchanged": 0, "drafts": [item]}
    assert client.get(BOARD).json()[0]["title"] == original["title"]
    fake = dict(bundle, patient_id=original["id"])
    assert client.post(BOARD + "/import", json=fake).status_code == 409
    invalid = dict(bundle, hypotheses=[dict(item, pro=[original["id"]])])
    assert client.post(BOARD + "/import", json=invalid).status_code == 422
    path = BOARD + "/" + item["id"]
    assert client.put(path, json={**decision, "version": 1}).json()["version"] == 1
    assert client.post(BOARD + "/import", json=bundle).json() == {"unchanged": 0, "drafts": [item]}
    assert client.put(path, json={**decision, "version": 1, "title": "Другая редакция вопроса"}).json()["version"] == 2
    assert client.post(BOARD + "/import", json=bundle).status_code == 409
