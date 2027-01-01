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
        return json.dumps({"links": [{"kind": "plan_actual", "first": {"id": "S1", "quote": left},
                                     "second": {"id": "S2", "quote": right}}]})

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
            assert pair["first"]["quote"] == left and pair["second"]["quote"] == right
        assert "Не передавать" not in calls[-1] and "ClinicTest" not in calls[-1]
    assert len(calls) == (2 if fail else 1)
    run = session.scalar(select(IngestionRun).filter_by(kind="context_assist"))
    assert left not in str(run.report) and right not in str(run.report)
    assert "context_batches" not in client.get(BASE + "/runs").text
    client.post("/api/files/" + docs[0]["source_file_id"] + "/retract", json={"reason": "Ошибка"}).raise_for_status()
    assert client.get(url).json()["status"] == "stale"
    assert not client.get(url).json()["links"]
