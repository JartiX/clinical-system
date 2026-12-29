"""Подтверждение, границы доступа и конкурирующие действия с помощником на вымышленных картах."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.extraction.catalog import base_terms
from app.model_gateway import Gateway
from app.model_privacy import PRIVACY_MESSAGE
from app.models import (
    Account,
    AssistantHint,
    AssistantRequest,
    AuditEvent,
    Document,
    Fact,
    IngestionRun,
    Patient,
    SourceFile,
    TerminologyBaseEdit,
)

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
TEXT = "Принимаю сертралин 50 мг."
REVIEW = BASE + "/assistant/review"
HINTS = BASE + "/assistant/hints"


@pytest.fixture
def proxy(client, monkeypatch):
    """Подменяем транспорт ниже шлюза, чтобы проверить реальный журнал и обработку отказов."""
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "test-model")
    monkeypatch.setattr(settings, "local_litellm_url", "http://127.0.0.1:7777/v1")
    monkeypatch.setattr(settings, "local_litellm_model", "test-local")
    calls = []

    def handle(self, request):
        calls.append(json.loads(request.content)["messages"][0]["content"])
        return httpx.Response(403, text="PRIVATE_RESPONSE")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    return calls


def _excerpt(client, engine, text=TEXT, quote=TEXT):
    upload(client, text, "беседа 2025-03-10.txt")
    work(engine)
    (doc,) = client.get(BASE + "/documents").json()
    url = BASE + f"/documents/{doc['id']}/assist"
    return url, {"version": doc["version"], "start": 0, "end": len(quote), "quote": quote}


def _approve(client, url, body):
    response = client.post(url, json=body)
    response.raise_for_status()
    assert response.headers["cache-control"] == "no-store"
    return dict(body, token=response.json()["token"], confirmed=True)


def _review(client, fact_id, **body):
    response = client.post(f"/api/facts/{fact_id}/review", json=body)
    response.raise_for_status()
    return response.json()["id"]


def _edit_catalog(session):
    term = next(t for t in base_terms() if t.code == "N06AB06")
    session.add(
        TerminologyBaseEdit(
            id=term.base_id,
            label="Тестовое название",
            version=2,
            updated_by="эксперт",
            reason="Тест",
        )
    )
    session.commit()


def test_preview_is_bound_to_user_document_selection_and_route(client, engine, session, proxy, monkeypatch):
    url, body = _excerpt(client, engine)
    upload(client, TEXT, code="Another")
    work(engine)
    approved = _approve(client, url, body)
    assert client.post(url.replace("ClinicTest", "Another"), json=approved).status_code == 409
    for changes in ({"version": 2}, {"quote": "PRIVATE"}, {"start": 1, "quote": TEXT[1:]}):
        response = client.post(url, json=approved | changes)
        assert response.status_code == 409 and "PRIVATE" not in response.text
    for invalid in (
        dict(body, confirmed=True),
        dict(approved, confirmed="true"),
        dict(approved, confirmed=False),
        dict(approved, prompt="PRIVATE"),
        dict(approved, route="local"),
    ):
        response = client.post(url, json=invalid)
        assert response.status_code == 422 and "PRIVATE" not in response.text
    for setting, value in (("litellm_model", "other"), ("model_provider", "local")):
        with monkeypatch.context() as patch:
            patch.setattr(settings, setting, value)
            assert client.post(url, json=approved).status_code == 409
    doctor = session.scalar(select(Account))
    session.add(Account(login="второй", role="doctor", password_hash=doctor.password_hash))
    session.commit()
    client.post(
        "/api/auth/login", json={"login": "второй", "password": "синтетический-пароль"}
    ).raise_for_status()
    assert client.post(url, json=approved).status_code == 409
    assert proxy == []


@pytest.mark.parametrize("data_class", ["personal", "deidentified"])
def test_class_and_role_checked_before_preview_and_send(
    client, session, engine, proxy, monkeypatch, data_class
):
    url, body = _excerpt(client, engine)
    approved = _approve(client, url, body)
    source = session.scalar(select(SourceFile))
    source.data_class = data_class
    session.commit()
    for request in (body, approved):
        assert client.post(url, json=request).status_code == 409
    session.scalar(select(Patient)).data_class = session.scalar(select(Document)).data_class = data_class
    session.commit()
    for request in (body, approved):
        assert client.post(url, json=request).status_code == 409
    monkeypatch.setattr(settings, "model_provider", "local")
    if data_class == "personal":
        assert client.post(url, json=body).status_code == 409
        assert client.post(url, json=approved).status_code == 409
        local = approved
    else:
        local = _approve(client, url, body)
    for role, expected in (("expert", 404), ("admin", 403)):
        session.scalar(select(Account)).role = role
        session.commit()
        assert client.post(url, json=local).status_code == expected
        assert client.get(HINTS).status_code == expected
    assert not proxy


def test_private_neighbor_blocks_preview(client, engine, session, proxy):
    url, body = _excerpt(client, engine, TEXT + "\nPRIVATE@example.invalid")
    response = client.post(url, json=body)
    assert response.status_code == 422 and response.json()["detail"] == PRIVACY_MESSAGE
    assert "PRIVATE" not in response.text and not proxy
    assert session.scalar(select(AssistantRequest)) is None


def test_changed_alias_invalidates_preview(client, engine, session, proxy):
    url, body = _excerpt(client, engine, TEXT + " Ответил TEST_ALIAS.")
    approved = _approve(client, url, body)
    session.scalar(select(Patient)).aliases = ["Test_Alias"]
    session.commit()
    response = client.post(url, json=approved)
    assert response.status_code == 422 and response.json()["detail"] == PRIVACY_MESSAGE
    assert "TEST_ALIAS" not in response.text and not proxy


def test_expiry_and_catalog_change_require_new_confirmation(client, engine, session, proxy):
    url, body = _excerpt(client, engine)
    old = _approve(client, url, body)
    session.scalar(select(AssistantRequest)).created_at -= timedelta(minutes=11)
    session.commit()
    assert client.post(url, json=old).status_code == 409
    current = _approve(client, url, body)
    _edit_catalog(session)
    assert client.post(url, json=current).status_code == 409
    assert not proxy


def test_refusal_consumes_token_once_without_logging_text(client, engine, session, proxy, caplog):
    url, body = _excerpt(client, engine, TEXT + " Пример PRIVATE_INPUT.")
    approved = _approve(client, url, body)
    assert not proxy
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(client.post, url, json=approved) for _ in range(2)]
        results = sorted((job.result(timeout=30) for job in jobs), key=lambda r: r.status_code)
    assert [r.status_code for r in results] == [200, 409]
    assert results[0].json()["error"] == "Шлюз отклонил запрос."
    assert client.post(url, json=approved).status_code == 409
    assert len(proxy) == 1 and "PRIVATE_INPUT" in proxy[0]
    run = session.scalars(select(IngestionRun).where(IngestionRun.kind == "fragment_assist")).one()
    assert run.status == "failed" and len(run.report["model_calls"]) == 1
    assert run.report["model_calls"][0]["status"] == "failed"
    public = client.get(f"/api/runs/{run.id}").json()["report"]
    assert set(public) == {"count", "discarded"}
    audit = list(session.scalars(select(AuditEvent.action)))
    logged = repr((audit, public, run.report)) + caplog.text + results[0].text
    assert "PRIVATE" not in logged and approved["token"] not in logged and TEXT not in logged


@pytest.fixture
def selection(client, engine, proxy):
    for day, dose, action in ((1, 50, "Назначен"), (2, 100, "Принимаю")):
        upload(client, f"{action} сертралин {dose} мг. PRIVATE_SOURCE.", f"беседа 2025-03-0{day}.txt")
    work(engine)
    facts = client.get(BASE + "/facts").json()["facts"]
    assert len(facts) == 2
    ids = [_review(client, f["id"], status="confirmed", note="PRIVATE_NOTE") for f in facts]
    return {"task": "changes", "fact_ids": ids}


def test_fact_selection_and_prompt_are_closed(client, engine, session, proxy, selection, monkeypatch):
    upload(client, TEXT, code="Another")
    work(engine)
    (other,) = client.get("/api/patients/Another/facts").json()["facts"]
    foreign = _review(client, other["id"], status="confirmed")
    first, second = selection["fact_ids"]
    approved = _approve(client, REVIEW, selection)
    for changes, status in (
        ({"fact_ids": [first, first]}, 422),
        ({"fact_ids": [first, foreign]}, 409),
        ({"fact_ids": [second, first]}, 409),
        ({"task": "discrepancies"}, 409),
        ({"records": ["PRIVATE"]}, 422),
    ):
        response = client.post(REVIEW, json=approved | changes)
        assert response.status_code == status and "PRIVATE" not in response.text
    assert not proxy

    def respond(self, prompt, *, review):
        assert review
        proxy.append(prompt)
        return json.dumps(
            {
                "findings": [
                    {"option": "Q1", "text": "PRIVATE_MODEL"},
                    {"option": "Q999"},
                    {"option": "Q1"},
                    {"option": "Q1"},
                ]
            }
        )

    monkeypatch.setattr(Gateway, "complete", respond)
    response = client.post(REVIEW, json=approved)
    response.raise_for_status()
    result = response.json()
    assert result["discarded"] == 3 and len(result["findings"]) == 1
    assert set(result["findings"][0]["fact_ids"]) == {first, second}
    (prompt,) = proxy
    for field in ("PRIVATE", "ClinicTest", first, second, "2025-03", "Принимаю"):
        assert field not in prompt
    assert "PRIVATE" not in response.text
    report = session.scalar(select(IngestionRun.report).where(IngestionRun.kind == "fact_assist"))
    assert set(report) == {"model_calls", "count", "discarded"}
    assert "PRIVATE" not in repr(report)


def test_review_does_not_send_mixed_source_classes(client, session, selection, proxy):
    approved = _approve(client, REVIEW, selection)
    session.scalar(select(SourceFile)).data_class = "personal"
    session.commit()
    for body in (selection, approved):
        assert client.post(REVIEW, json=body).status_code == 409
    assert not proxy


def test_extra_response_fields_are_not_returned_or_logged(client, session, selection, monkeypatch):
    def malformed(self, request):
        content = '{"findings":[{"option":"Q1"}],"explanation":"PRIVATE_RESPONSE"}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", malformed)
    approved = _approve(client, REVIEW, selection)
    result = client.post(REVIEW, json=approved).raise_for_status().json()
    assert result["findings"] == [] and result["error"] == "Ответ модели не прошёл проверку формата."
    run = session.scalars(select(IngestionRun).where(IngestionRun.kind == "fact_assist")).one()
    assert run.status == "failed" and "PRIVATE" not in repr((run.report, result))
    assert client.post(REVIEW, json=approved).status_code == 409


def test_review_during_request_invalidates_findings(client, selection, monkeypatch):
    approved = _approve(client, REVIEW, selection)
    entered, resume = Event(), Event()

    def respond(self, prompt, *, review):
        entered.set()
        assert resume.wait(10)
        return '{"findings":[{"option":"Q1"}]}'

    monkeypatch.setattr(Gateway, "complete", respond)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(client.post, REVIEW, json=approved)
        try:
            assert entered.wait(10)
            _review(client, selection["fact_ids"][0], status="rejected")
        finally:
            resume.set()
        response = job.result(timeout=12)
    response.raise_for_status()
    assert response.json()["error"] and not response.json()["findings"]
    assert client.post(REVIEW, json=selection).status_code == 409


@pytest.mark.parametrize("change", ["catalog", "retract"])
def test_late_result_cannot_create_hints(client, engine, session, proxy, monkeypatch, change):
    url, body = _excerpt(client, engine)
    approved = _approve(client, url, body)
    source_id = session.scalar(select(SourceFile.id))
    candidate = dict(session.scalar(select(Fact.value)), start=0, end=len(TEXT), negated=True)

    def delayed(doc, gateway, *, focus):
        if change == "catalog":
            _edit_catalog(session)
        else:
            client.post(f"/api/files/{source_id}/retract", json={"reason": "Ошибка"}).raise_for_status()
        return [candidate], 0

    monkeypatch.setattr("app.api.assistant.model_candidates", delayed)
    result = client.post(url, json=approved).raise_for_status().json()
    assert result["error"] and result["ids"] == [] and result["count"] == 0
    assert session.scalar(select(AssistantHint)) is None


@pytest.mark.parametrize("full", [True, False])
def test_model_cannot_reintroduce_corrected_statement(client, engine, session, proxy, monkeypatch, full):
    text = "Я не жалуюсь на тремор"
    url, body = _excerpt(client, engine, text + ".", text)
    original = session.scalar(select(Fact))
    corrected = _review(client, original.id, status="corrected", changes={"label": "Бессонница"})
    attrs = {
        "label": "Тремор",
        "subject": "patient",
        "author": "patient",
        "negated": True,
        "negation_scope": "denied",
    }
    answer = {"extractions": [{"symptom": text, "symptom_attributes": attrs}]}

    def respond(self, prompt):
        proxy.append(prompt)
        return json.dumps(answer, ensure_ascii=False)

    monkeypatch.setattr(Gateway, "complete", respond)
    if full:
        client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
        work(engine)
    else:
        approved = _approve(client, url, body)
        result = client.post(url, json=approved).raise_for_status().json()
        assert not result.get("error") and not result["discarded"]
    assert len(proxy) == 1
    (hint,) = client.get(HINTS).json()["hints"]
    assert client.post(HINTS + "/" + hint["id"], json={"decision": "add"}).status_code == 409
    assert not hint["can_add"] and hint["fact_id"] == corrected
    (fact,) = client.get(BASE + "/facts").json()["facts"]
    assert fact["id"] == corrected and fact["label"] == "Бессонница"
    assert len(client.get(f"/api/facts/{corrected}/versions").json()) == 2


@pytest.mark.parametrize("catalog_changed", [False, True])
def test_hint_addition_is_atomic_and_requires_current_dictionary(
    client,
    engine,
    session,
    proxy,
    monkeypatch,
    catalog_changed,
):
    text = "По утрам шум в голове"
    url, body = _excerpt(client, engine, text + ".", text)
    attrs = {
        "label": "шум в голове",
        "new_term": "шум в голове",
        "subject": "patient",
        "author": "patient",
        "negated": False,
        "negation_scope": "affirmed",
    }
    answer = {"extractions": [{"symptom": text, "symptom_attributes": attrs}]}
    monkeypatch.setattr(Gateway, "complete", lambda *_: json.dumps(answer, ensure_ascii=False))
    result = client.post(url, json=_approve(client, url, body)).raise_for_status().json()
    (hint_id,) = result["ids"]
    path = f"{HINTS}/{hint_id}"
    body = {"decision": "add"}
    assert session.scalar(select(Fact)) is None
    upload(client, TEXT, code="Another")
    assert client.post(path.replace("ClinicTest", "Another"), json=body).status_code == 409
    if catalog_changed:
        _edit_catalog(session)
        assert client.post(path, json=body).status_code == 409
        (hint,) = client.get(HINTS).json()["hints"]
        assert hint["catalog_changed"] and not hint["can_add"]
        assert session.scalar(select(Fact)) is None
        client.post(path, json={"decision": "dismiss"}).raise_for_status()
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(client.post, path, json=body) for _ in range(2)]
            assert sorted(job.result(timeout=12).status_code for job in jobs) == [200, 409]
        fact = session.scalars(select(Fact)).one()
        assert fact.confirmation_status == "unconfirmed" and fact.value["review_reason"] == "meaning"
    assert client.post(path, json=body).status_code == 409
    assert client.get(HINTS).json()["pending"] == 0
    assert len(list(session.scalars(select(IngestionRun).where(IngestionRun.kind == "hint_review")))) == 1
