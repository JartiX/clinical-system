"""Автоматическая сверка после обработки выбранных документов."""

import json

import pytest
from sqlalchemy import select

from app.model_gateway import Gateway, GatewayError
from app.models import IngestionRun

from . import test_facts_api
from .test_facts_api import BASE, upload, work
from .test_language_assistance import _configure

client = test_facts_api.client


@pytest.mark.parametrize("fail", [False, True])
def test_links_after_extraction_are_private_scoped_and_repeatable(client, engine, monkeypatch, session, fail):
    left, right = "Назначен сертралин 50 мг.", "Я принимаю сертралин 25 мг."
    upload(client, left, "консультация 2025-01-11.txt")
    upload(client, right, "беседа 2025-01-12.txt")
    upload(client, "Не передавать.", "беседа 2025-01-13.txt")
    work(engine)
    _configure(monkeypatch)
    docs = client.get(BASE + "/documents").json()
    url = BASE + "/context-links"
    assert client.get(url).json()["status"] == "none"
    calls = []

    def respond(self, prompt, **kwargs):
        if not kwargs.get("links"):
            return '{"extractions":[]}'
        calls.append(prompt)
        if fail:
            raise GatewayError("unavailable")
        if prompt.startswith("Проверка пояснений"):
            return '{"links":[{"id":0,"valid":true}]}'
        if prompt.startswith("Независимая сверка"):
            return '{"links":[{"id":0,"status":"ok","revision":""}]}'
        return '{"links":[]}'

    def analyze(rows, complete, **kwargs):
        assert [r["text"] for r in rows] == [left, right]
        try:
            complete(json.dumps([row["text"] for row in rows], ensure_ascii=False))
        except GatewayError:
            return {"links": [], "processed": set(), "failed_batches": 1, "discarded": 0}
        sources = [
            {"fragment_id": row["fragment_id"], "start": row["start"], "end": row["start"] + len(row["text"])}
            for row in rows
        ]
        return {
            "links": [{"kind": "plan_actual", "sources": sources, "explanation": "Дозы различаются."}],
            "processed": {r["fragment_id"] for r in rows}, "failed_batches": 0, "discarded": 0,
        }

    monkeypatch.setattr("app.assistant.chain_analysis.analyze", analyze)
    monkeypatch.setattr(Gateway, "complete", respond)
    for _ in range(2):
        payload = {"document_ids": [d["id"] for d in docs[:2]], "use_model": True, "compare_fragments": True}
        client.post(BASE + "/extract", json=payload).raise_for_status()
        work(engine)
        result = client.get(url).raise_for_status().json()
        assert result["documents"] == 2 and result["status"] == ("failed" if fail else "ready")
        assert client.get(BASE + "/facts").json()["last_run"]["status"] == "done"
        if not fail:
            (pair,) = result["links"]
            assert [v["quote"] for v in pair["sources"]] == [left, right]
            assert all(v["fact_ids"] for v in pair["sources"])
        assert "Не передавать" not in calls[-1] and "ClinicTest" not in calls[-1]
    assert len(calls) == (2 if fail else 3)
    run = session.scalar(select(IngestionRun).filter_by(kind="context_assist"))
    assert left not in str(run.report) and right not in str(run.report)
    history = client.get(BASE + "/runs").text
    assert "chain_cache" not in history and "chain_result" not in history
    if not fail:
        endpoint = url + "/" + pair["id"] + "/decision"
        body = {"decision": "confirmed", "revision": pair["revision"]}
        assert client.post(endpoint, json=body).raise_for_status().json()["ok"]
        assert client.post(endpoint, json=body).status_code == 409
        assert client.get(url).json()["links"][0]["decision"] == "confirmed"
    client.post("/api/files/" + docs[0]["source_file_id"] + "/retract", json={"reason": "Ошибка"}).raise_for_status()
    assert client.get(url).json()["status"] == "stale"
    assert not client.get(url).json()["links"]


def test_context_batches_continue_without_repeating_extraction(client, engine, monkeypatch):
    from app.config import settings

    upload(client, "Начал приём препарата.\nЧерез день отменил.")
    work(engine)
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "model_max_calls", 1)
    calls = []

    def analyze(rows, complete, **kwargs):
        complete("первое окно")
        complete("второе окно")
        complete("сверка")
        return {"links": [], "processed": {r["fragment_id"] for r in rows}, "discarded": 0, "failed_batches": 0}

    def complete(self, prompt, **kwargs):
        calls.append(prompt if kwargs.get("links") else "извлечение")
        return '{"links":[]}' if kwargs.get("links") else '{"extractions":[]}'

    monkeypatch.setattr("app.assistant.chain_analysis.analyze", analyze)
    monkeypatch.setattr(Gateway, "complete", complete)
    client.post(BASE + "/extract", json={"use_model": True, "compare_fragments": True}).raise_for_status()
    for step in range(3):
        work(engine)
        assert client.get(BASE + "/facts").json()["queued"] == (step < 2)
    assert calls == ["извлечение", "первое окно", "второе окно", "сверка"]
    assert client.get(BASE + "/context-links").json()["status"] == "empty"


def test_same_request_in_parallel_uses_a_single_call(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    from app.assistant.document_links import ChainRequests

    calls = []

    def complete(self, prompt, **kwargs):
        calls.append(prompt)
        return '{"links":[]}'

    monkeypatch.setattr(Gateway, "complete", complete)
    patient = SimpleNamespace(code="demo", data_class="synthetic", aliases=[])
    requests = ChainRequests(None, patient, "version", {}, limit=1)
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(requests, ["same"] * 6)) == ['{"links":[]}'] * 6
    assert calls == ["same"]


def test_uncertain_explanation_stays_flagged_and_invalid_excluded():
    from app.assistant.chain_quality import _check

    def complete(prompt):
        if prompt.startswith("Проверка пояснений"):
            return '{"links":[{"id":0,"valid":true},{"id":1,"valid":false}]}'
        return '{"links":[{"id":0,"status":"unclear"},{"id":1,"status":"wrong"}]}'

    assert _check(complete, [({"id": "a"}, {}), ({"id": "b"}, {})]) == ([{"id": "a", "uncertain": True}], 0)
