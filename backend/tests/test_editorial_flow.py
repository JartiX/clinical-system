"""Публикации текстов и словаря через HTTP на синтетических данных."""

import csv
import io
import json
from copy import deepcopy
from hashlib import sha256

import pytest
from sqlalchemy import select

from app.api import guidelines
from app.models import AuditEvent, Patient

from . import test_auth
from .test_auth import PASSWORD, USERS, create, login
from .test_hypotheses import _doc

client = test_auth.client
LIBRARY = "/api/guidelines"
HISTORY = LIBRARY + "/KR789/history"
IMPORT = LIBRARY + "/import"
DRAFTS = LIBRARY + "/drafts"
EDITIONS = LIBRARY + "/editions/"
BOARD = "/api/patients/Editorial/hypotheses"
TERMS = "/api/terminology"
SNAPSHOTS = TERMS + "/snapshots"
ADMIN = "/api/admin/terminology/snapshots"


@pytest.fixture
def expert(client):
    login(client)
    create(client, "doctor")
    create(client, "expert")
    login(client, "expert")
    return client


def _preview(client, data, name="пример.csv"):
    return client.post(LIBRARY + "/preview", files={"file": (name, data)})


def _publish(client, body):
    result = client.post(IMPORT, json=body)
    assert result.status_code == 200, result.text
    assert result.json() == {"changed": True, "count": len(body["document"]["items"])}
    return client.get(HISTORY).json()


@pytest.fixture
def edit(expert):
    preview = _preview(expert, json.dumps(_doc()).encode(), "KR789.json").json()
    initial = _publish(expert, {**preview, "verified": True, "kind": "import", "reason": "Первая сверка"})
    assert len(initial["publications"]) == 1
    current = expert.get(EDITIONS + initial["previous"]).json()
    doc = current["document"]
    doc["items"][0].update(section="Уточнённый раздел", text="Исправленный текст")
    return {
        "kind": "edit",
        "previous": current["previous"],
        "revision": current["revision"],
        "source_edition": current["edition_id"],
        "document": doc,
        "reason": "Сверено с источником",
    }


def _draft(client, edit):
    original = client.get(EDITIONS + edit["source_edition"]).json()["document"]
    body = {**edit, "original": original, "reviewed_ids": ["K001"]}
    result = client.post(DRAFTS, json=body)
    assert result.status_code == 200, result.text
    saved = result.json()
    assert saved["version"] == 1
    return {**body, "id": saved["id"], "version": 1}


@pytest.mark.parametrize(("field", "value"), [("source_file", "другой.pdf"), ("pages", 15), ("version", "2")])
def test_fix_keeps_original_metadata_in_drafts_and_publications(expert, edit, field, value):
    draft = _draft(expert, edit)
    original = expert.get(HISTORY).json()
    altered = {**edit["document"], field: value}
    assert expert.post(DRAFTS, json={**draft, "document": altered}).status_code == 422
    change = {**edit, "document": altered, "verified": True}
    assert expert.post(IMPORT, json=change).status_code == 422
    assert expert.get(HISTORY).json() == original
    saved = expert.get(DRAFTS + "/" + draft["id"]).json()
    assert saved["version"] == 1
    assert saved["document"][field] == draft["original"][field]


def test_correct_point_location_without_changing_original(expert, edit):
    edit["document"]["items"][0]["page"] = 4
    publication = _publish(expert, {**edit, "verified": True})
    doc = expert.get(EDITIONS + publication["previous"]).json()["document"]
    assert doc["items"][0]["page"] == 4
    assert doc["pages"] == 7
    assert doc["source_file"] == "пример.pdf"


def test_edition_preserves_reference_and_restore_rejects_stale_requests(expert, edit, session):
    session.add(Patient(code="Editorial", data_class="synthetic"))
    session.commit()
    old = edit["previous"]
    archive = EDITIONS + old
    original = expert.get(archive).json()["document"]
    draft = _draft(expert, edit)
    login(expert, "doctor")
    (source,) = expert.get(LIBRARY).json()
    assert source["edition_id"] == old
    decision = {"title": "Учебная гипотеза", "guideline_ids": [source["id"]]}
    saved = expert.post(BOARD, json=decision).json()
    assert not saved["needs_review"]
    change = {**edit, "verified": True}
    assert expert.post(IMPORT, json=change).status_code == 403
    login(expert, "expert")
    updated = _publish(expert, change)
    new = updated["previous"]
    assert new != old
    assert expert.post(IMPORT, json=change).status_code == 409
    login(expert, "doctor")
    assert expert.get(archive).json()["document"] == original
    assert expert.get(archive + "/export.json").json() == _doc()
    current, archived = expert.get(LIBRARY, params={"include_archived": True}).json()
    assert archived == {**source, "is_current": False}
    assert current["text"] == "Исправленный текст" and current["section"] == "Уточнённый раздел"
    assert current["source_section"] == source["section"]
    assert current["publication_id"] == updated["publications"][0]["id"]
    (stale,) = expert.get(BOARD).json()
    assert stale["needs_review"] and stale["stale_fact_ids"] == []
    assert stale["guideline_ids"] == stale["stale_guideline_ids"] == decision["guideline_ids"]
    assert expert.post(BOARD, json=decision).status_code == 409
    login(expert, "expert")
    restore = {
        "kind": "restore",
        "source_edition": old,
        "previous": new,
        "revision": updated["revision"],
        "document": original,
        "reason": "Вернуть проверенный текст",
        "verified": True,
    }
    assert expert.post(IMPORT, json={**restore, "document": edit["document"]}).status_code == 409
    restored = _publish(expert, restore)
    assert restored["previous"] == old and restored["revision"] != edit["revision"]
    events = restored["publications"]
    assert [row["edition_id"] for row in events] == [old, new, old]
    assert [row["kind"] for row in events] == ["restore", "edit", "import"]
    assert [row["is_current"] for row in events] == [True, False, False]
    assert [row["reason"] for row in events] == [restore["reason"], edit["reason"], "Первая сверка"]
    assert all(row["author"] == "expert" and row["created_at"] for row in events)
    assert len({row["id"] for row in events}) == 3
    assert expert.get(BOARD).json()[0]["needs_review"] is False
    assert expert.post(IMPORT, json=change).status_code == 409
    assert expert.post(DRAFTS, json=draft).status_code == 409
    assert expert.get(HISTORY).json() == restored
    assert expert.get(DRAFTS + "/" + draft["id"]).json()["version"] == 1
    audit = session.scalars(select(AuditEvent).where(AuditEvent.action == "POST " + IMPORT)).all()
    assert {str(row.object_id) for row in audit if row.status == 200} == {row["id"] for row in events}
    assert any(row.actor == "doctor" and row.status == 403 for row in audit)
    assert any(row.actor == "expert" and row.status == 409 for row in audit)


def test_private_draft_ownership_version_and_atomic_publication(expert, edit):
    draft = _draft(expert, edit)
    path = DRAFTS + "/" + draft["id"]
    publish = {**edit, "verified": True, "draft_id": draft["id"], "draft_version": 1}
    before = expert.get(HISTORY).json()
    login(expert, "admin")
    expert.post(USERS, json={"role": "expert", "login": "second", "password": PASSWORD}).raise_for_status()
    for role in ("admin", "doctor", "second"):
        login(expert, role)
        if role == "second":
            assert expert.get(DRAFTS).json() == []
        else:
            assert expert.get(DRAFTS).status_code == 403
        denied = 404 if role == "second" else 403
        assert expert.get(path).status_code == denied
        assert expert.post(DRAFTS, json=draft).status_code == denied
        assert expert.post(path + "/discard", json={"version": 1}).status_code == denied
        assert expert.post(IMPORT, json=publish).status_code == denied
    login(expert, "expert")
    (entry,) = expert.get(DRAFTS).json()
    assert entry["id"] == draft["id"] and entry["version"] == 1
    altered = {**draft, "original": edit["document"]}
    assert expert.post(DRAFTS, json=altered).status_code == 409
    assert expert.post(DRAFTS, json={**draft, "reviewed_ids": ["K088"]}).status_code == 422
    updated = expert.post(DRAFTS, json={**draft, "reviewed_ids": []}).json()
    assert updated["version"] == 2 and updated["reviewed_ids"] == []
    assert expert.post(DRAFTS, json=draft).status_code == 409
    assert expert.post(path + "/discard", json={"version": 1}).status_code == 409
    assert expert.post(IMPORT, json=publish).status_code == 409
    publish["draft_version"] = 2
    unrelated = deepcopy(publish)
    unrelated["document"]["items"][0]["text"] = "Совсем другой текст"
    assert expert.post(IMPORT, json=unrelated).status_code == 409
    for invalid in ({"verified": False}, {"reason": ""}, {"document": _doc("2")}):
        assert expert.post(IMPORT, json={**publish, **invalid}).status_code == 422
    assert expert.get(path).json() == updated
    assert expert.get(HISTORY).json() == before
    assert len(expert.get(LIBRARY, params={"include_archived": True}).json()) == 1
    _publish(expert, publish)
    assert expert.get(DRAFTS).json() == []
    assert expert.get(path).status_code == 404


def test_failed_install_keeps_draft_and_rolls_back_edition(expert, edit, monkeypatch, session):
    draft = _draft(expert, edit)
    path = DRAFTS + "/" + draft["id"]
    stored = expert.get(path).json()
    assert stored["document"]["items"][0]["source_section"] == draft["original"]["items"][0]["section"]
    before = expert.get(HISTORY).json()
    install = guidelines.install

    def fail_after_flush(*args, **kwargs):
        install(*args, **kwargs)
        raise ValueError("Ошибка после записи редакции")

    monkeypatch.setattr(guidelines, "install", fail_after_flush)
    body = {**edit, "verified": True, "draft_id": draft["id"], "draft_version": 1}
    result = expert.post(IMPORT, json=body)
    assert result.status_code == 422 and result.json()["detail"] == "Ошибка после записи редакции"
    assert expert.get(HISTORY).json() == before
    assert expert.get(path).json() == stored
    (source,) = expert.get(LIBRARY, params={"include_archived": True}).json()
    assert source["edition_id"] == edit["previous"] and source["is_current"]
    event = session.scalar(
        select(AuditEvent).where(AuditEvent.action == "POST " + IMPORT, AuditEvent.status == 422)
    )
    assert event and event.actor == "expert"


def test_discard_draft_without_publication(expert, edit):
    before = expert.get(HISTORY).json()
    draft = _draft(expert, edit)
    path = DRAFTS + "/" + draft["id"] + "/discard"
    assert expert.post(path, json={"version": 1}).status_code == 204
    assert expert.post(path, json={"version": 1}).status_code == 404
    assert expert.get(DRAFTS).json() == []
    assert expert.get(HISTORY).json() == before


def _csv(header, rows, delimiter=";", encoding="utf-8-sig"):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=header, delimiter=delimiter, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode(encoding)


def _rows():
    doc = _doc()
    item = doc.pop("items")[0]
    doc["guideline_id"] = doc.pop("id")
    first = {**doc, **item, "text": '=1+2; "пример", строка\nпродолжение', "comment": "'=текст"}
    second = {**first, "id": "K002", "continues": "K001", "page": 4, "text": " +слово", "comment": "@заметка"}
    return [first, second]


def _header(client):
    template = client.get(LIBRARY + "/template.csv").content.decode("utf-8-sig")
    return next(csv.reader(io.StringIO(template), delimiter=";"))


def test_csv_preview_publication_and_reimport(expert):
    header = _header(expert)
    rows = _rows()
    rows[0]["comment"] = "''=текст"
    previews = []
    for delimiter, encoding in ((";", "utf-8-sig"), (",", "cp1251"), ("\t", "utf-8")):
        result = _preview(expert, _csv(header, rows, delimiter, encoding))
        assert result.status_code == 200, result.text
        previews.append(result.json())
    assert previews[0] == previews[1] == previews[2]
    assert expert.get(LIBRARY).json() == []
    doc = previews[0]["document"]
    first, second = doc["items"]
    assert first["text"] == rows[0]["text"] and first["comment"] == "'=текст"
    assert second["continues"] == "K001" and second["page"] == 4 and second["comment"] == "@заметка"
    history = _publish(expert, {**previews[0], "verified": True, "kind": "import", "reason": "Из таблицы"})
    response = expert.get(EDITIONS + history["previous"] + "/export.csv")
    exported = response.content
    assert exported.startswith(b"\xef\xbb\xbf") and "attachment" in response.headers["content-disposition"]
    first, second = csv.DictReader(io.StringIO(exported.decode("utf-8-sig")), delimiter=";")
    assert first["text"] == "'" + rows[0]["text"] and first["comment"] == "''=текст"
    assert second["text"] == "' +слово" and second["comment"] == "'@заметка"
    repeat = _preview(expert, exported).json()
    assert repeat["document"] == doc
    assert expert.post(IMPORT, json={**repeat, "verified": True}).json()["changed"] is False
    assert expert.get(HISTORY).json() == history


def test_invalid_csv_leaves_no_publications_or_drafts(expert):
    header = _header(expert)
    rows = _rows()
    for invalid in (header + ["text"], header + ["extra"], [key for key in header if key != "uur"]):
        assert _preview(expert, _csv(invalid, rows)).status_code == 422
    for change in ({"id": "K001"}, {"continues": "K002"}, {"page": 8}, {"title": "Другой текст"}):
        broken = deepcopy(rows)
        broken[1].update(change)
        assert _preview(expert, _csv(header, broken)).status_code == 422
    assert expert.get(HISTORY).json()["publications"] == []
    assert expert.get(LIBRARY, params={"include_archived": True}).json() == []
    assert expert.get(DRAFTS).json() == []


def test_failed_approval_does_not_create_baseline_snapshot(expert):
    entry = expert.post(TERMS, json={"fact_type": "diagnosis", "label": "Учебный диагноз"}).json()
    decision = TERMS + "/" + entry["id"] + "/decision"
    assert expert.post(decision, json={"status": "approved"}).status_code == 422
    assert expert.get(SNAPSHOTS).json() == []


def test_snapshot_publication_comparison_and_immutable_exports(expert):
    login(expert, "doctor")
    baseline = expert.get(TERMS + "/export.csv").content
    label = "Учебное ощущение качания"
    entry = expert.post(TERMS, json={"fact_type": "symptom", "label": label}).json()
    decision = TERMS + "/" + entry["id"] + "/decision"
    assert expert.get(SNAPSHOTS).json() == []
    assert expert.post(decision, json={"status": "approved"}).status_code == 403
    login(expert, "expert")
    approved = expert.post(decision, json={"status": "approved"}).json()
    published = expert.get(TERMS + "/export.csv").content
    assert label in published.decode("utf-8-sig") and label not in baseline.decode("utf-8-sig")
    history = expert.get(SNAPSHOTS).json()
    new, old = history
    assert old["action"] == "baseline" and old["actor"] is None
    assert new["action"] == "approve" and new["actor"] == "expert" and new["object_id"] == entry["id"]
    assert new["terms"] == old["terms"] + 1 and new["aliases"] == old["aliases"]
    assert new["number"] > old["number"]
    comparison = f"/{new['number']}/compare?previous={old['number']}"
    term = {"fact_type": "symptom", "label": label, "code": approved["code"], "unit": "", "alias": ""}
    for role in ("expert", "doctor", "admin"):
        login(expert, role)
        allowed, denied = (ADMIN, SNAPSHOTS) if role == "admin" else (SNAPSHOTS, ADMIN)
        assert expert.get(allowed).json() == history
        assert expert.get(allowed + comparison).json() == [{"before": None, "after": term}]
        assert expert.get(denied).status_code == 403
        assert expert.get(denied + comparison).status_code == 403
        for item, content in ((new, published), (old, baseline)):
            path = f"/{item['number']}/export.csv"
            assert expert.get(denied + path).status_code == 403
            assert expert.get(allowed + path).content == content
            assert sha256(content).hexdigest() == item["checksum"]
    login(expert, "expert")
    assert expert.post(decision, json={"status": "approved"}).status_code == 409
    assert expert.get(SNAPSHOTS).json() == history
    expert.post(decision, json={"status": "revoked"}).raise_for_status()
    revoked, *previous = expert.get(SNAPSHOTS).json()
    assert previous == history and revoked["action"] == "revoke"
    assert revoked["checksum"] == old["checksum"]
    compare = SNAPSHOTS + f"/{revoked['number']}/compare"
    assert expert.get(compare, params={"previous": new["number"]}).json() == [{"before": term, "after": None}]
    assert expert.get(compare, params={"previous": old["number"]}).json() == []
    assert expert.get(compare, params={"previous": revoked["number"]}).status_code == 422
    assert expert.get(SNAPSHOTS + f"/{new['number']}/export.csv").content == published
    assert expert.get(SNAPSHOTS + f"/{old['number']}/export.csv").content == baseline
    assert expert.get(SNAPSHOTS + f"/{revoked['number'] + 1}/export.csv").status_code == 404
