"""Приёмка служебных справочников через общий HTTP API и синтетические документы."""

from sqlalchemy import select

from app.ingest.pipeline import IncomingFile
from app.models import AuditEvent, VocabularyEntry
from app.vocabulary import sync_vocabulary

from . import test_auth
from .test_auth import create, login
from .test_documents import TALK, _load

client = test_auth.client
URL = "/api/admin/reference-data"
HEADER = "kind;code;label;description;version\n"
NEW = {"code": "cardiologist", "label": "Кардиолог", "version": 0}
DRAFT = {"kind": "specialty", "source": NEW}


def check(client, draft):
    response = client.post(URL + "/preview", json=draft)
    assert response.status_code == 200, response.text
    return response.json()


def save(client, draft):
    plan = check(client, draft)
    assert not plan["errors"] and plan["token"], plan
    response = client.post(URL + "/apply", json={**draft, "token": plan["token"]})
    assert response.json() == {"saved": len(plan["rows"])}


def rows(client):
    return {row["code"]: row for row in client.get(URL + "?kind=specialty").json()}


def test_versions_csv_and_audit(client, session, content):
    login(client)
    original = rows(client)["psychiatrist"]
    csv = client.get(URL + "/export.csv?kind=specialty").content.decode("utf-8-sig")
    assert csv.startswith("kind;code;label;description;version")
    assert not check(client, {"kind": "specialty", "source": csv})["rows"]
    updated = csv.replace(";Психиатр;;", ';Врач-психиатр;"Описание; с разделителем";')
    updated += "specialty;cardiologist;Кардиолог;;\n"
    draft = {"kind": "specialty", "source": updated}
    plan = check(client, draft)
    assert len(plan["rows"]) == 2 and plan["unchanged"] == len(rows(client)) - 1
    assert "cardiologist" not in rows(client)
    assert client.post(URL + "/apply", json=draft).status_code == 422
    tampered = {**draft, "source": updated.replace("Кардиолог", "Хирург"), "token": plan["token"]}
    assert client.post(URL + "/apply", json=tampered).status_code == 409
    assert "cardiologist" not in rows(client)
    save(client, draft)
    assert client.post(URL + "/apply", json={**draft, "token": plan["token"]}).status_code == 409
    sync_vocabulary(session, content)
    session.commit()
    assert rows(client)["cardiologist"]["actor"] == "admin"
    edited = rows(client)["psychiatrist"]
    assert edited["version"] == 2 and edited["label"] == "Врач-психиатр"
    assert edited["description"] == "Описание; с разделителем"
    assert edited["history"] == [{k: v for k, v in original.items() if k not in ("history", "code")}]
    assert check(client, {"kind": "specialty", "source": csv})["errors"]
    save(
        client,
        {
            "kind": "specialty",
            "source": {
                "code": original["code"],
                "label": original["label"],
                "version": edited["version"],
            },
        },
    )
    restored = rows(client)["psychiatrist"]
    assert restored["version"] == 3 and restored["label"] == original["label"]
    assert [v["version"] for v in restored["history"]] == [1, 2]
    events = session.scalars(select(AuditEvent).where(AuditEvent.action == "POST " + URL + "/apply"))
    assert sorted(e.status for e in events if e.actor == "admin") == [200, 200, 409, 409, 422]


def test_admin_only_and_conflicts(client, session):
    assert client.get(URL + "?kind=specialty").status_code == 401
    login(client)
    for kind in ("data_class", "epistemic_status", "confirmation_status"):
        assert client.get(URL, params={"kind": kind}).status_code == 422
        assert client.post(URL + "/preview", json={**DRAFT, "kind": kind}).status_code == 422
    for extra in ({"attributes": {}}, {"regex": ".*"}, {"kind": "data_class"}, {"actor": "other"}):
        assert client.post(URL + "/preview", json={**DRAFT, "source": {**NEW, **extra}}).status_code == 422
    csv = HEADER + "specialty;cardiologist;Кардиолог;;\n"
    for line in (
        "specialty;cardiologist;Кардиолог;;",
        "specialty;cardiologist;Другой;;",
        "specialty;test;кардиолог;;",
        "specialty;test;ПСИХИАТР;;",
        "specialty;bad.code;Тест;;",
        "data_class;personal;Тест;;1",
        "specialty;test;=1+1;;",
        "specialty;test;Тест; @формула;",
        "specialty;test;Тест;\t+1;",
        "specialty;test;Тест;текст\x00;",
        "specialty;test;Тест;;2",
    ):
        result = check(client, {"kind": "specialty", "source": csv + line})
        assert not result["token"] and result["errors"], line
    assert check(client, {**DRAFT, "source": {**NEW, "code": "psychiatrist"}})["errors"]
    assert session.scalar(select(VocabularyEntry).where(VocabularyEntry.code == "cardiologist")) is None
    create(client, "doctor")
    create(client, "expert")
    for role in ("doctor", "expert"):
        login(client, role)
        assert client.get(URL + "?kind=specialty").status_code == 403
        assert client.get(URL + "/export.csv?kind=specialty").status_code == 403
        assert client.post(URL + "/preview", json=DRAFT).status_code == 403
        assert client.post(URL + "/apply", json={**DRAFT, "token": "0" * 64}).status_code == 403


def test_new_codes_in_document_and_list(client, session, content):
    [document] = _load(session, content, [IncomingFile("транскрипт беседы.txt", TALK.encode())])
    login(client)
    create(client, "doctor")
    save(client, DRAFT)
    save(client, {"kind": "document_type", "source": {"code": "note", "label": "Заметка", "version": 0}})
    login(client, "doctor")
    public = client.get("/api/vocabulary").json()
    assert any(v["code"] == "note" and "actor" not in v and "history" not in v for v in public)
    response = client.patch(
        f"/api/documents/{document.id}", json={"doc_type": "note", "specialty": "cardiologist"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["doc_type_label"] == "Заметка"
    assert response.json()["specialty_label"] == "Кардиолог"
    login(client)
    save(client, {**DRAFT, "source": {**NEW, "version": 1, "label": "Врач-кардиолог"}})
    login(client, "doctor")
    [current] = client.get("/api/patients/SYN-2/documents").json()
    assert current["specialty_label"] == "Врач-кардиолог" and current["specialty"] == "cardiologist"


def test_legacy_fields_and_competing_edits(client, session):
    login(client)
    row = session.scalar(
        select(VocabularyEntry).where(
            VocabularyEntry.kind == "specialty", VocabularyEntry.code == "psychiatrist"
        )
    )
    row.attributes = {"external_codes": ["A"]}
    row.description = "  =1+1"
    session.commit()
    assert ";'  =1+1;" in client.get(URL + "/export.csv?kind=specialty").text
    before = {"kind": "specialty", "source": {"code": "psychiatrist", "label": "Врач", "version": 1}}
    token = check(client, before)["token"]
    save(client, {**before, "source": {**before["source"], "label": "Врач-психиатр"}})
    assert client.post(URL + "/apply", json={**before, "token": token}).status_code == 409
    session.refresh(row)
    assert row.label == "Врач-психиатр" and row.attributes["external_codes"] == ["A"]
