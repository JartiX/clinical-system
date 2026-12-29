"""Обоснования и решения врача на синтетических источниках."""

import json
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile

import pytest
from sqlalchemy import select

from app.files import delete_file
from app.hypotheses.import_guidelines import import_guidelines
from app.models import Account, IngestionRun, Patient, SourceFile

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
BOARD = BASE + "/hypotheses"
LIBRARY = "/api/guidelines"
OTHER = "/api/patients/Other/hypotheses"


def _doc(version="1"):
    return {
        "id": "KR789",
        "title": "Учебная КР",
        "version": version,
        "source_file": "пример.pdf",
        "pages": 7,
        "items": [
            {
                "id": "K001",
                "section_no": "1.1",
                "section": "Пример",
                "page": 3,
                "uur": "B",
                "udd": 2,
                "text": "Полный текст пункта " + version,
                "comment": "Обсудить с врачом",
            }
        ],
    }


def _load(session, tmp_path, version="1"):
    path = tmp_path / "KR789.json"
    path.write_text(json.dumps(_doc(version)), encoding="utf-8")
    assert import_guidelines(session, path) == 1
    session.commit()


def test_corrected_section_keeps_source_text_and_edition(client, session):
    from app.models import GuidelineEdition

    key = "KR176:9c5084c7cba6"
    original = {
        **_doc()["items"][0],
        "id": "KR176:K001:9c5084c7cba6",
        "section_no": "2.1",
        "section": "Ж алобы и анамнез",
    }
    edition = GuidelineEdition(id=key, guideline_id="KR176", items=[original], is_current=True)
    session.add(edition)
    session.commit()
    (first,) = client.get(LIBRARY, params={"q": "Жалобы и анамнез"}).json()
    assert first["source_section"] == "Ж алобы и анамнез" and first["section"] == "Жалобы и анамнез"
    assert first["id"] == original["id"]
    assert first["text"] == original["text"] and first["comment"] == original["comment"]
    assert edition.items[0]["section"] == "Ж алобы и анамнез"
    other = GuidelineEdition(id="KR176:000000000001", guideline_id="KR176", items=[original], is_current=False)
    session.add(other)
    session.commit()
    current, old = client.get(LIBRARY, params={"include_archived": True}).json()
    assert current == first and old["section"] == original["section"] and "source_section" not in old


def test_import_archive_search_exact_text_and_versions(client, session, tmp_path):
    path = tmp_path / "docs.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("pilot/kb/KR789_name.json", json.dumps(_doc()))
        archive.writestr("pilot/kb/TEST_kb.json", "не импортировать")
        archive.writestr("pilot/other/KR123.json", "не импортировать")
    assert import_guidelines(session, path) == 1
    session.commit()
    _load(session, tmp_path)
    (item,) = client.get(LIBRARY, params={"q": "ОБСУДИТЬ"}).json()
    assert item["item_id"] == "K001" and item["guideline_id"] == "KR789"
    for key, value in _doc()["items"][0].items():
        if key != "id":
            assert item[key] == value
    assert client.get(LIBRARY, params={"q": "другая глава"}).json() == []
    doc = _doc()
    doc["items"] *= 2
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        import_guidelines(session, broken)
    _load(session, tmp_path, "2")
    current, old = client.get(LIBRARY + "?include_archived=true").json()
    assert old == {**item, "is_current": False}
    assert current["id"] != old["id"] and current["version"] == "2"
    assert client.get(LIBRARY).json() == [current]


def test_continuation_keeps_original_number(client, session, tmp_path):
    doc = _doc()
    doc["items"].append({**doc["items"][0], "id": "K002", "continues": "K001"})
    path = tmp_path / "KR789.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert import_guidelines(session, path) == 2
    session.commit()
    first, second = client.get(LIBRARY).json()
    assert second["continues"] == first["item_id"] and second["item_id"] == "K002"
    doc["items"].pop(0)
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        import_guidelines(session, path)


def _review(client, fact_id, status="confirmed"):
    response = client.post(f"/api/facts/{fact_id}/review", json={"status": status})
    response.raise_for_status()
    return response.json()["id"]


@pytest.fixture
def decision(client, engine, session, tmp_path):
    _load(session, tmp_path)
    upload(client, "Бессонница. Тремора нет.")
    work(engine)
    facts = client.get(BASE + "/facts").json()["facts"]
    pro, contra = sorted(facts, key=lambda f: f["negated"])
    assert client.post(BOARD, json={"title": "Пример", "pro": [pro["id"]]}).status_code == 409
    return {
        "title": "Рабочая гипотеза",
        "description": "Сопоставить два наблюдения",
        "status": "accepted",
        "rationale": "Проверка по пункту",
        "missing": "Длительность",
        "next_step": "Повторная беседа",
        "pro": [_review(client, pro["id"])],
        "contra": [_review(client, contra["id"])],
        "guideline_ids": [client.get(LIBRARY).json()[0]["id"]],
        "origin": "model",
    }


def test_decision_review_changed_fact_and_edition(client, session, tmp_path, decision):
    response = client.post(BOARD, json=decision)
    response.raise_for_status()
    saved = response.json()
    assert saved["author"] == "врач" and saved["origin"] == "model" and not saved["needs_review"]
    path = BOARD + "/" + saved["id"]
    old = decision["pro"][0]
    correction = client.post(
        f"/api/facts/{old}/review",
        json={"status": "corrected", "changes": {"label": "Изменённое наблюдение"}},
    )
    correction.raise_for_status()
    updated = correction.json()["id"]
    _load(session, tmp_path, "2")
    (stale,) = client.get(BOARD).json()
    assert stale["needs_review"] and stale["stale_fact_ids"] == [old]
    assert stale["stale_facts"][0]["id"] == old and stale["stale_facts"][0]["label"]
    assert stale["stale_guideline_ids"] == decision["guideline_ids"]
    body = {**decision, "version": 1, "pro": [updated]}
    assert client.put(path, json=body).status_code == 409
    body.update(guideline_ids=[client.get(LIBRARY).json()[0]["id"]])
    assert client.put(path, json={**body, "pro": [old]}).status_code == 409
    fixed = client.put(path, json=body).json()
    assert not fixed["needs_review"] and fixed["version"] == 2
    assert fixed["history"][0]["pro"] == [old]
    assert fixed["history"][0]["guideline_ids"] == decision["guideline_ids"]
    body.update(version=2, status="needs_data", guideline_ids=[], rationale="Нет подходящего пункта")
    del body["origin"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(client.put, path, json=body) for _ in range(2)]
        assert sorted(job.result(timeout=12).status_code for job in jobs) == [200, 409]
    (result,) = client.get(BOARD).json()
    assert result["origin"] == "model" and result["guideline_ids"] == []
    assert [row["version"] for row in result["history"]] == [1, 2, 3]
    assert [
        run.report["version"]
        for run in session.scalars(
            select(IngestionRun).where(IngestionRun.kind == "hypothesis").order_by(IngestionRun.started_at)
        )
    ] == [1, 2, 3]
    source = session.scalar(select(SourceFile))
    delete_file(session, source.id, "Ошибка", source.file_name, "врач")
    session.commit()
    (after_delete,) = client.get(BOARD).json()
    assert after_delete["needs_review"] and not after_delete["stale_facts"]
    assert set(after_delete["stale_fact_ids"]) == {updated, *decision["contra"]}


def test_invalid_links_and_author(client, session, decision):
    for changes in [
        {"title": "   "},
        {"status": "unknown"},
        {"rationale": "  "},
        {"author": "другой"},
        {"pro": []},
        {"guideline_ids": []},
        {"contra": decision["pro"]},
        {"guideline_ids": decision["guideline_ids"] * 2},
        {"description": "а\x00б"},
    ]:
        assert client.post(BOARD, json={**decision, **changes}).status_code == 422
    session.add(Patient(code="Other", data_class="synthetic"))
    session.commit()
    assert client.post(OTHER, json=decision).status_code == 409
    draft = client.post(BOARD, json={"title": "Черновик"}).json()
    assert draft["status"] == "proposed" and draft["origin"] == "clinician"
    change = {"title": "Уточнение", "version": 1}
    assert client.put(OTHER + "/" + draft["id"], json=change).status_code == 404
    assert client.put(BOARD + "/" + draft["id"], json={**change, "origin": "model"}).status_code == 422
    rejected = _review(client, decision["pro"][0], "rejected")
    assert client.post(BOARD, json={**decision, "pro": [rejected]}).status_code == 409
    assert client.get(OTHER).json() == []


def test_access(client, session):
    session.add(Patient(code="Other", data_class="deidentified"))
    account = session.scalar(select(Account).where(Account.login == "врач"))
    account.role = "expert"
    session.commit()
    assert client.get(LIBRARY).status_code == 200
    assert client.get(OTHER).status_code == 404
    assert client.post(OTHER, json={"title": "Пример"}).status_code == 404
    account.role = "admin"
    session.commit()
    assert client.get(LIBRARY).status_code == 403
    assert client.get(OTHER).status_code == 403
    client.cookies.clear()
    assert client.get(OTHER).status_code == 401
    assert client.get(LIBRARY).status_code == 401
