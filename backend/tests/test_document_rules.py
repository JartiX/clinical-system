"""Проверка правил на вымышленных документах через HTTP и обычную загрузку."""

from sqlalchemy import select

from app.document_rules import with_document_rules
from app.ingest.drafts import build_file_draft
from app.ingest.pipeline import IncomingFile
from app.models import DocumentRuleVersion

from . import test_auth, test_reference_data
from .test_auth import create, login
from .test_documents import _load

client = test_auth.client
URL = "/api/admin/document-rules"
RULE = {
    "match": "name",
    "phrase": "Тест ЭЭГ",
    "doc_type": "instrumental_study",
    "specialty": "neurologist",
    "splitter": "paragraphs",
    "active": True,
}


def plan(client, source):
    preview = client.post(URL + "/preview", json={"source": source})
    assert preview.status_code == 200, preview.text
    return {"source": source, "token": preview.json()["token"]}


def save(client, source):
    result = client.post(URL + "/apply", json=plan(client, source))
    assert result.status_code == 200, result.text
    return result.json()["saved"]


def test_admin_versions_and_ingestion(client, session, content):
    assert client.get(URL).status_code == 401
    login(client)
    assert with_document_rules(session, content) is content
    create(client, "doctor")
    create(client, "expert")
    change = plan(client, RULE)
    assert session.scalar(select(DocumentRuleVersion)) is None
    assert (
        client.post(URL + "/apply", json={**change, "source": {**RULE, "specialty": None}}).status_code == 409
    )
    assert client.post(URL + "/apply", json=change).status_code == 200
    [snapshot] = client.get(URL).json()["rules"]
    assert snapshot["author"] == "admin"
    [document] = _load(session, content, [IncomingFile("ТЕСТ_ээг_20250501.txt", b"demo")])
    assert (document.doc_type, document.author_specialty) == ("instrumental_study", "neurologist")
    archived = dict(RULE, rule_id=snapshot["rule_id"], version=1, active=False)
    assert save(client, archived) == 1
    assert client.post(URL + "/preview", json={"source": archived}).status_code == 409
    assert with_document_rules(session, content) is content and not content.document_rules
    session.refresh(document)
    assert document.doc_type == "instrumental_study"
    history = URL + "/" + snapshot["rule_id"] + "/history"
    assert [v["active"] for v in client.get(history).json()] == [False, True]
    for role in ("doctor", "expert"):
        login(client, role)
        for path in (URL, history, URL + "/export.csv"):
            assert client.get(path).status_code == 403
        assert client.post(URL + "/preview", json={"source": RULE}).status_code == 403
        assert client.post(URL + "/apply", json=change).status_code == 403


def test_new_vocabulary(client, session, content):
    login(client)
    test_reference_data.save(client, test_reference_data.DRAFT)
    test_reference_data.save(
        client,
        {
            "kind": "document_type",
            "source": {"code": "trace", "label": "Кардиограмма", "version": 0},
        },
    )
    catalog = client.get(URL).json()
    assert catalog["specialty"]["cardiologist"] == "Кардиолог"
    assert catalog["document_type"]["trace"] == "Кардиограмма"
    save(client, dict(RULE, doc_type="trace", specialty="cardiologist", phrase="Кривая ЭКГ"))
    [document] = _load(session, content, [IncomingFile("Кривая ЭКГ.txt", b"demo")])
    assert (document.doc_type, document.author_specialty) == ("trace", "cardiologist")


def test_literal_and_conflict(client, session, content):
    login(client)
    save(client, RULE)
    other = dict(RULE, match="text", phrase="Демо (А+Б)", splitter="lines")
    sample = {"rule": other, "name": "Тест ЭЭГ.txt", "head": "Демо (А+Б)"}
    assert not client.post(URL + "/trial", json=sample).json()["matched"]
    assert client.post(URL + "/trial", json={**sample, "name": "demo.pdf"}).json()["matched"]
    save(client, other)
    save(client, dict(RULE, phrase="Тест сводки", splitter="dated_headers", doc_type=None, specialty=None))
    overlay = with_document_rules(session, content)

    def draft(name, text):
        return build_file_draft(name, text.encode(), overlay)

    assert draft("demo.txt", "\n1\n2\n3\n4\nДЕМО (А+Б)").splitter == "lines"
    for text in ("Демо ААБ", "1\n2\n3\n4\n5\nДемо (А+Б)", "Демо\n(А+Б)"):
        assert draft("demo.txt", text).documents[0].doc_type == "unknown"
    ambiguous = draft("Тест_ЭЭГ.txt", sample["head"]).documents[0]
    assert ambiguous.doc_type == "unknown"
    assert any("несколько правил" in n["text"] for n in ambiguous.notes)
    assert draft("Тест ЭЭГ.txt", "Первичный осмотр").documents[0].doc_type == "psychiatric_exam"
    assert draft("Тест ЭЭГ.txt", "Консультация\nДата визита: 12.02.2025").splitter == "consultations"
    assert draft("беседа с матерью.txt", sample["head"]).documents[0].doc_type == "informant_interview"
    assert draft("Тест ЭЭГ.csv", "abc;def\n1;2").splitter == "table"
    visits = draft("Тест сводки.md", "20240101_Невролог\nДемо\n20240202_Уролог\nПример")
    assert [d.specialty for d in visits.documents] == ["neurologist", "urologist"]


def test_validation_and_csv(client, session):
    login(client)
    for invalid in (
        {"phrase": "=ТЕСТ"},
        {"phrase": ".*"},
        {"phrase": "беседа"},
        {"doc_type": "questionnaire"},
        {"phrase": "аудит.xlsx"},
        {"phrase": "Ритм.txt"},
        {"phrase": "@печать"},
        {"splitter": "table"},
        {"specialty": "no_such_code"},
        {"pattern": ".*"},
        {"match": "patient"},
    ):
        result = client.post(URL + "/preview", json={"source": {**RULE, **invalid}})
        assert result.status_code == 422
    save(client, RULE)
    csv = client.get(URL + "/export.csv").content.decode("utf-8-sig")
    assert plan(client, csv)["token"] is None
    change = csv.replace("Тест ЭЭГ", "Другой текст") + ";;text;Тестовая запись;lines;informant_record;;1\n"
    duplicate = change + ";;text;ТЕСТОВАЯ_запись;lines;informant_record;;1\n"
    assert client.post(URL + "/preview", json={"source": duplicate}).status_code == 422
    assert len(session.scalars(select(DocumentRuleVersion)).all()) == 1
    assert save(client, change) == 2
    assert len(client.get(URL).json()["rules"]) == 2
    old = plan(client, dict(RULE, phrase="Новая запись"))
    save(client, dict(RULE, phrase="Ещё запись"))
    assert client.post(URL + "/apply", json=old).status_code == 409
