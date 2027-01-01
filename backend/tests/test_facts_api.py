"""Сквозные сценарии приёма, фонового извлечения, проверки и изменения источников."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.main import app
from app.auth.accounts import password_hash
from app.config import settings
from app.db import get_session
from app.deidentification.masking import digest
from app.extraction.jobs import run_next
from app.model_gateway import GatewayError
from app.models import Account, IngestionRun


@pytest.fixture
def client(session, engine, monkeypatch):
    def database():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(settings, "extraction_worker", False)
    for name in ("local_litellm_url", "local_litellm_model", "litellm_model", "litellm_url"):
        monkeypatch.setattr(settings, name, None)
    app.dependency_overrides[get_session] = database
    try:
        with TestClient(app) as c:
            c.headers["X-Requested-With"] = "XMLHttpRequest"
            password = "синтетический-пароль"
            session.add(Account(login="врач", role="doctor", password_hash=password_hash(password)))
            session.commit()
            c.post("/api/auth/login", json={"login": "врач", "password": password}).raise_for_status()
            yield c
    finally:
        app.dependency_overrides.clear()


def work(engine):
    with Session(engine) as db, db.begin():
        assert run_next(db)


def upload(client, text, name="консультация 2025-03-10.txt", code="ClinicTest"):
    response = client.post(
        f"/api/patients/{code}/files", data={"data_class": "synthetic"}, files={"files": (name, text.encode())}
    )
    assert response.status_code == 200, response.text


BASE = "/api/patients/ClinicTest"


def test_parallel_first_upload_and_competing_review(client, engine):
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [
            pool.submit(upload, client, "Тремора нет.", "консультация 2025-02-01.txt"),
            pool.submit(upload, client, "Бессонница.", "беседа 2025-02-02.txt"),
        ]
        for job in jobs:
            job.result(timeout=12)
    work(engine)
    view = client.get(BASE + "/facts").json()
    assert not view["queued"] and view["documents"] == len(view["facts"]) == 2
    fact = view["facts"][0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [
            pool.submit(client.post, f"/api/facts/{fact['id']}/review", json={"status": status, "reviewer": name})
            for name, status in (("А", "confirmed"), ("Б", "rejected"))
        ]
        assert sorted(job.result(timeout=12).status_code for job in jobs) == [200, 409]
    assert len(client.get(f"/api/facts/{fact['id']}/versions").json()) == 2
    doc = fact["sources"][0]["doc_id"]
    assert client.get(f"/api/documents/{doc}?patient_code=Other").status_code == 404
    assert client.get(f"/api/documents/{doc}?patient_code=ClinicTest").is_success


def test_manual_negation_and_drug_identity_survive_reprocessing(client, engine):
    upload(client, "Принимаю сертралин 50 мг.", "беседа 2025-03-10.txt")
    work(engine)

    def correct(changes):
        (fact,) = client.get(BASE + "/facts").json()["facts"]
        response = client.post(
            f"/api/facts/{fact['id']}/review", json={"status": "corrected", "reviewer": "А", "changes": changes}
        )
        response.raise_for_status()

    correct({"negated": True})
    assert not client.get(BASE + "/facts").json()["courses"]
    correct({"negated": False, "label": "Метформин", "dose": "850 мг"})
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    view = client.get(BASE + "/facts").json()
    (fact,) = view["facts"]
    assert (fact["action"], fact["negated"], fact["code"]) == ("taking", False, "A10BA02")
    assert view["courses"][0]["label"] == "Метформин"
    assert "сертралин" in fact["sources"][0]["quote"]


def test_queued_model_request_has_fixed_documents_and_retries_only_temporary_errors(client, engine, monkeypatch):
    upload(client, "Первый текст.", "беседа 2025-01-01.txt")
    upload(client, "Второй текст.", "беседа 2025-01-02.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "litellm_model", "example-model")
    calls = []

    def fake(doc, gateway, local_candidates, *, discovery):
        calls.append(doc.text)
        if doc.text.startswith("Первый") and len(calls) == 1:
            raise GatewayError("unavailable")
        if doc.text.startswith("Второй"):
            raise GatewayError("refused")
        return [], 0

    monkeypatch.setattr("app.extraction.pipeline.model_candidates", fake)
    first = client.post(BASE + "/extract", json={"use_model": True}).json()
    assert first["job_id"] == client.post(BASE + "/extract", json={"use_model": True}).json()["job_id"]
    upload(client, "Поздний текст.", "беседа 2025-01-03.txt")
    work(engine)
    work(engine)
    with Session(engine) as db, db.begin():
        retry = db.scalar(select(IngestionRun).where(IngestionRun.status == "queued"))
        assert retry and retry.report["retry_only"]
        retry.started_at = datetime.now(UTC) - timedelta(seconds=1)
    work(engine)
    assert calls == ["Первый текст.", "Второй текст.", "Первый текст."]
    assert client.get(BASE + "/facts").json()["failed"] == 1


def test_mixed_file_batch_and_undated_table_never_turn_questions_into_symptoms(client, engine):
    response = client.post(
        BASE + "/files",
        data={"data_class": "synthetic"},
        files=[
            ("files", ("broken.xlsx", b"PK\x03\x04broken")),
            ("files", ("опросник.csv", "Имя;Бессонница;Тремор\nТест;Нет;Нет".encode())),
            ("files", ("беседа 2025-01-01.txt", "Тревога.".encode())),
        ],
    )
    response.raise_for_status()
    report = response.json()["report"]
    assert report["totals"]["files_skipped"] == 1
    work(engine)
    view = client.get(BASE + "/facts").json()
    assert view["documents"] == 1 and [f["label"] for f in view["facts"]] == ["Тревога"]


def test_extraction_review_roundtrip_and_retry(client, engine):
    raw = "💡 Назначен сертралин 50 мг. Тремора нет.\nРост 160 см.\nВес 80 кг."
    upload(client, raw)
    assert client.get(BASE + "/facts").json()["queued"]
    work(engine)
    view = client.get(BASE + "/facts").json()
    assert not view["queued"] and view["last_run"]["report"]["created"] == len(view["facts"]) == 5
    assert client.get(BASE + "/measurements").json() == []
    assert client.get(BASE + "/validate").json()["conforms"]
    for fact in view["facts"]:
        for s in fact["sources"]:
            assert raw[s["start"] : s["end"]] == s["quote"]
    bmi = next(f for f in view["facts"] if f.get("derived"))
    assert len(bmi["sources"]) == 2
    med = next(f for f in view["facts"] if f["fact_type"] == "medication")
    url = f"/api/facts/{med['id']}/review"
    reviewer = "врач"
    assert client.post(url, json={"reviewer": " ", "status": "confirmed"}).status_code == 422
    assert (
        client.post(
            url, json={"reviewer": reviewer, "status": "corrected", "changes": {"sources": []}}
        ).status_code
        == 422
    )
    edited = client.post(url, json={"reviewer": reviewer, "status": "corrected", "changes": {"dose": "25 мг"}})
    assert edited.status_code == 200, edited.text
    assert client.post(url, json={"reviewer": reviewer, "status": "rejected"}).status_code == 409
    assert client.post(BASE + "/extract", json={}).json()["queued"]
    work(engine)
    after = client.get(BASE + "/facts").json()
    assert after["last_run"]["report"]["unchanged"] == 5
    assert after["courses"][0]["doses"] == ["25 мг"]
    assert client.get(BASE + "/validate").json()["conforms"]
    new_id = edited.json()["id"]
    versions = client.get(f"/api/facts/{new_id}/versions").json()
    assert [v["dose"] for v in versions] == ["25 мг", "50 мг"]
    assert versions[0]["reviewer"] == reviewer and versions[0]["sources"] == versions[1]["sources"]
    assert client.post(f"/api/facts/{new_id}/review", json={"reviewer": reviewer, "status": "rejected"}).is_success
    assert not client.get(BASE + "/facts").json()["courses"]
    assert any(r["agent"] == reviewer and r["kind"] == "fact_review" for r in client.get(BASE + "/runs").json())


def test_sources_follow_current_documents_and_retractions(client, engine):
    name = "консультация 2025-03-10.txt"
    upload(client, "Бессонница.", name)
    work(engine)
    upload(client, "Бессонница. Другое заключение.", "осмотр психиатра 2025-03-10.txt")
    work(engine)

    def facts():
        return client.get(BASE + "/facts").json()["facts"]

    (fact,) = facts()
    assert len(fact["sources"]) == 2
    client.post(
        f"/api/facts/{fact['id']}/review", json={"reviewer": "Эксперт", "status": "confirmed"}
    ).raise_for_status()
    files = client.get(BASE + "/files").json()
    sf = next(f for f in files if f["file_name"] == name)
    path = "/api/files/" + sf["id"]
    client.post(path + "/retract", json={"reason": "проверка"}).raise_for_status()
    (remaining,) = facts()
    assert len(remaining["sources"]) == 1 and remaining["status"] == "confirmed"
    client.post(path + "/restore").raise_for_status()
    assert len(facts()[0]["sources"]) == 2
    client.post(path + "/delete", json={"reason": "ошибка", "confirm_name": name}).raise_for_status()
    assert len(facts()[0]["sources"]) == 1
    doc_id = facts()[0]["sources"][0]["doc_id"]
    client.patch("/api/documents/" + doc_id, json={"doc_date": "2025-03-12"}).raise_for_status()
    (moved,) = facts()
    assert moved["date"] == "2025-03-12" and moved["sources"][0]["doc_id"] != doc_id
    assert moved["status"] == "unconfirmed"
    upload(client, "Тремор.", "осмотр психиатра 2025-03-10.txt")
    work(engine)
    assert [f["code"] for f in facts()] == ["tremor"]


def test_repeated_visits_keep_separate_dates(client, engine):
    upload(
        client,
        "Консультация специалиста\nДата приема: 11.02.2025\nНазначен Золофт 25 мг.\n"
        "Консультация специалиста\nДата приёма: 03.03.2025\nПовысить Золофт до 50 мг.",
    )
    work(engine)
    view = client.get(BASE + "/facts").json()
    assert view["documents"] == 2
    (course,) = view["courses"]
    assert [p["start"] for p in course["periods"]] == ["2025-02-11", "2025-03-03"]


def test_course_views_recompute_from_current_reviewed_evidence(client, engine):
    upload(client, "Назначения:\nТерапия:\n2) т. Сертралин 25 мг утром.")
    work(engine)
    upload(client, "Повысить дозу сертралина до 50 мг.", "консультация 2025-03-12.txt")
    work(engine)
    upload(client, "Отменить сертралин.", "консультация 2025-03-14.txt")
    work(engine)
    upload(client, "Назначен сертралин 20 мг утром и 15 мг вечером.", "консультация 2025-03-15.txt")
    work(engine)

    def facts(verified_only=False):
        response = client.get(BASE + "/facts", params={"verified_only": verified_only})
        response.raise_for_status()
        return response.json()

    def decide(fact, status, *, context=False):
        response = client.post(
            f"/api/facts/{fact['id']}/review", json={"status": status, "verified_context": context},
        )
        response.raise_for_status()
        return response.json()["id"]

    before = facts()
    rx, change, stop, disputed = before["facts"]
    assert rx["review_reason"] == "meaning" and rx["sources"] and disputed["quality_issue"] == "dose"
    (preview,) = before["medication_courses"]["preliminary"]
    assert preview["fact_ids"] == [rx["id"], change["id"], stop["id"]]
    assert preview["start"] == "2025-03-10" and preview["end"] == "2025-03-14"
    assert before["medication_courses"]["verified"] == []
    assert before["medication_courses"]["excluded"] == [{"fact_id": disputed["id"], "reason": "dose"}]
    assert rx["id"] not in before["courses"][0]["fact_ids"]

    change_id = decide(change, "confirmed")
    mixed = facts()["medication_courses"]
    (preview,) = mixed["preliminary"]
    (verified,) = mixed["verified"]
    assert preview["fact_ids"] == [rx["id"], change_id, stop["id"]] and preview["doses"] == ["25 мг", "50 мг"]
    assert verified["fact_ids"] == [change_id] and verified["doses"] == ["50 мг"]
    assert verified["start"] is None and verified["end"] is None
    timeline = facts(verified_only=True)
    assert timeline["courses"] == [verified] and "medication_courses" not in timeline

    rx_id = decide(rx, "confirmed", context=True)
    stop_id = decide(stop, "rejected")
    result = facts()["medication_courses"]
    assert result["preliminary"] == result["verified"]
    (course,) = result["verified"]
    assert course["fact_ids"] == [rx_id, change_id]
    assert course["start"] == "2025-03-10" and course["end"] is None
    assert {item["fact_id"]: item["reason"] for item in result["excluded"]} == {
        stop_id: "rejected", disputed["id"]: "dose",
    }


def test_privacy_permissions_enforced_at_api(client, engine, monkeypatch):
    name = "беседа abcdefabcde12345.txt"
    raw = "Тремор отрицаю.".encode()
    file = {"files": (name, raw)}
    data = {"data_class": "deidentified"}
    assert client.post(BASE + "/files", files=file, data=data).status_code == 422
    assert client.post("/api/tables/names", files=file, data=data).status_code == 422
    assert client.post(BASE + "/files", files=file, data={"data_class": "personal"}).status_code == 422
    data["privacy_approval"] = digest("ClinicTest", [(name, raw)])
    assert client.post(BASE + "/files", files={"files": (name, raw + b"!")}, data=data).status_code == 422
    assert client.post(BASE + "/files", files=file, data=data).is_success
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "litellm_model", "demo")
    assert not client.get(BASE + "/facts").json()["model_available"]
    assert client.post(BASE + "/extract", json={"use_model": True}).status_code == 422


def test_review_changes_or_retires_dependent_measurement(client, engine):
    upload(client, "Рост 160 см.\nВес 80 кг.")
    work(engine)

    def facts():
        return client.get(BASE + "/facts").json()["facts"]

    weight = next(f for f in facts() if f["unit"] == "кг")
    response = client.post(
        f"/api/facts/{weight['id']}/review",
        json={
            "reviewer": "Эксперт",
            "status": "corrected",
            "changes": {"amount": 64},
        },
    )
    response.raise_for_status()
    assert [f["amount"] for f in facts() if f.get("derived")] == [25]
    bmi = next(f for f in facts() if f.get("derived"))
    client.post(
        f"/api/facts/{bmi['id']}/review",
        json={
            "reviewer": "Эксперт",
            "status": "corrected",
            "changes": {"amount": 25.1},
        },
    ).raise_for_status()
    client.post(
        f"/api/facts/{response.json()['id']}/review",
        json={
            "reviewer": "Эксперт",
            "status": "rejected",
        },
    ).raise_for_status()
    assert not any(f.get("derived") for f in facts())
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    assert not any(f.get("derived") for f in facts())


def test_model_timeout_retry_and_grounding(client, engine, monkeypatch):
    upload(client, "Плохо сплю. Ещё одно предложение.", "беседа 2025-01-30.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "litellm_model", "example-model")
    assert client.post(BASE + "/extract", json={"use_model": True}).is_success
    calls = []

    def send(self, request, **kwargs):
        calls.append(request)
        assert str(request.url) == "https://gateway.invalid/v1/chat/completions"
        if len(calls) == 1:
            raise httpx.ReadTimeout("Недоступен", request=request)
        answer = {
            "extractions": [
                {
                    "symptom": "Плохо сплю",
                    "symptom_attributes": {"label": "Бессонница", "author": "patient", "subject": "patient"},
                },
                {
                    "symptom": "Вымышленная цитата",
                    "symptom_attributes": {"label": "Тремор", "author": "patient", "subject": "patient"},
                },
            ]
        }
        return httpx.Response(
            200, request=request, json={"choices": [{"message": {"content": json.dumps(answer)}}]}
        )

    monkeypatch.setattr(httpx.Client, "send", send)
    work(engine)
    with Session(engine) as db, db.begin():
        retry = db.scalar(select(IngestionRun).where(IngestionRun.status == "queued"))
        assert retry and retry.report["retry_only"]
        retry.started_at = datetime.now(UTC) - timedelta(seconds=1)
    work(engine)
    monkeypatch.undo()
    view = client.get(BASE + "/facts").json()
    assert len(calls) == 2
    assert not view["failed"] and not view["queued"]
    assert view["last_run"]["report"]["rejected"] == 1
    (item,) = view["facts"]
    assert item["source_method"] == "model" and item["sources"][0]["quote"] == "Плохо сплю"
    assert item["review_reason"] == "meaning"
    assert client.post(f"/api/facts/{item['id']}/review", json={"status": "confirmed"}).status_code == 422
    assert "Плохо сплю" not in json.dumps(client.get(BASE + "/runs").json(), ensure_ascii=False)
    client.post(
        f"/api/facts/{item['id']}/review",
        json={
            "reviewer": "Эксперт",
            "status": "confirmed",
            "verified_context": True,
        },
    ).raise_for_status()
    path = "/api/files/" + client.get(BASE + "/files").json()[0]["id"]
    client.post(path + "/retract", json={"reason": "Проверка"}).raise_for_status()
    assert not client.get(BASE + "/facts").json()["facts"]
    client.post(path + "/restore").raise_for_status()
    (restored,) = client.get(BASE + "/facts").json()["facts"]
    assert restored["status"] == "confirmed" and restored["sources"] == item["sources"]


def test_rejected_prescription_stays_rejected_after_metadata_or_model_rerun(client, engine, monkeypatch):
    upload(client, "На ночь назначен сертралин 50 мг.")
    work(engine)
    (med,) = client.get(BASE + "/facts").json()["facts"]
    client.post(
        f"/api/facts/{med['id']}/review", json={"reviewer": "Эксперт", "status": "rejected"}
    ).raise_for_status()
    doc = med["sources"][0]["doc_id"]
    client.patch("/api/documents/" + doc, json={"specialty": "psychiatrist"}).raise_for_status()
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "litellm_model", "example-model")
    answer = {
        "extractions": [
            {
                "medication": "назначен сертралин 50 мг",
                "medication_attributes": {
                    "label": "Сертралин",
                    "author": "clinician",
                    "subject": "patient",
                    "action": "prescribed",
                    "intent": "prescription",
                    "dose": "50 мг",
                },
            }
        ]
    }
    monkeypatch.setattr("app.model_gateway.Gateway.complete", lambda self, prompt: json.dumps(answer))
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    view = client.get(BASE + "/facts").json()
    assert not view["failed"] and not view["courses"]
    (current,) = view["facts"]
    assert current["status"] == "rejected" and current["sources"][0]["doc_id"] != doc


def test_model_can_flag_a_rule_without_starting_a_course(client, engine, monkeypatch):
    quote = "Постоянно принимает венлафаксин 75 мг"
    upload(client, quote)
    work(engine)
    assert len(client.get(BASE + "/facts").json()["courses"]) == 1
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "litellm_model", "example-model")
    proposal = {
        "medication": quote,
        "medication_attributes": {
            "label": "Венлафаксин",
            "author": "clinician",
            "subject": "unclear",
            "action": "taking",
            "intent": "actual",
            "dose": "75 мг",
        },
    }
    answer = json.dumps({"extractions": [proposal]})
    monkeypatch.setattr("app.model_gateway.Gateway.complete", lambda self, prompt: answer)
    for mode in [True, False]:
        client.post(BASE + "/extract", json={"use_model": mode}).raise_for_status()
        work(engine)
        view = client.get(BASE + "/facts").json()
        (item,) = view["facts"]
        assert item["review_reason"] == "subject" and not view["courses"]
        assert not view["medication_courses"]["preliminary"]
        assert view["medication_courses"]["excluded"] == [{"fact_id": item["id"], "reason": "subject"}]
        assert item["id"] not in client.get(BASE + "/export.ttl").text
    url = f"/api/facts/{item['id']}/review"
    assert client.post(url, json={"status": "confirmed"}).status_code == 422
    client.post(url, json={"status": "confirmed", "verified_context": True}).raise_for_status()
    assert len(client.get(BASE + "/facts").json()["courses"]) == 1


def test_model_extracted_medication_with_exact_quote_enters_preliminary_course(client, engine, monkeypatch):
    quote = "Я принимаю тестолин 25 мг"
    upload(client, f"Пациент: {quote}.", "беседа 2025-03-10.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "litellm_model", "example-model")
    answer = json.dumps({"extractions": [{
        "medication": quote,
        "medication_attributes": {
            "label": "тестолин", "new_term": "тестолин", "action": "taking", "dose": "25 мг",
            "subject": "patient", "author": "patient", "negation_scope": "affirmed", "negated": False,
        },
    }]})
    monkeypatch.setattr("app.model_gateway.Gateway.complete", lambda *_: answer)
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)

    response = client.get(BASE + "/facts")
    response.raise_for_status()
    view = response.json()
    (fact,) = view["facts"]
    assert fact["source_method"] == "model" and fact["review_reason"] == "meaning" and fact["code"] is None
    assert fact["sources"][0]["quote"] == quote
    (course,) = view["medication_courses"]["preliminary"]
    assert course["fact_ids"] == [fact["id"]] and course["basis"] == "actual" and course["doses"] == ["25 мг"]
    assert not view["medication_courses"]["verified"] and not view["courses"]


def test_local_failure_preserves_facts_and_recovers_without_model(client, engine, monkeypatch):
    upload(client, "Бессонница.")
    work(engine)
    (initial,) = client.get(BASE + "/facts").json()["facts"]

    def broken(*args):
        raise ValueError()

    with monkeypatch.context() as patch:
        patch.setattr("app.extraction.pipeline.extract", broken)
        client.post(BASE + "/extract", json={}).raise_for_status()
        work(engine)
        failed = client.get(BASE + "/facts").json()
        assert failed["failed"] == 1 and not failed["model_failed"]
        assert failed["facts"] == [initial]
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    view = client.get(BASE + "/facts").json()
    assert not view["failed"] and view["facts"] == [initial]
