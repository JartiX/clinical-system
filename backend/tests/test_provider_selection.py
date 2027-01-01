"""Один явный маршрут. При изменениях не используем старое согласие и запасной адрес."""

import json

import httpx
import pytest
from pydantic import ValidationError

from app import model_gateway
from app.config import Settings, settings
from app.extraction.jobs import enqueue
from app.model_gateway import Gateway, GatewayError, route_for, route_revision
from app.models import IngestionRun, Patient

from . import test_facts_api
from .test_facts_api import upload, work

client = test_facts_api.client


@pytest.fixture
def config(monkeypatch, tmp_path):
    path = tmp_path / "test.env"
    for name in (
        "MODEL_PROVIDER",
        "SYNTHETIC_MODEL",
        "SYNTHETIC_REASONING_EFFORT",
        "LITELLM_URL",
        "LITELLM_MODEL",
        "LITELLM_KEY",
        "LOCAL_LITELLM_URL",
        "LOCAL_LITELLM_MODEL",
        "LOCAL_LITELLM_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    def make(
        provider,
        *,
        external="https://gateway.invalid/prefix/v2/chat/completions",
        local="http://[::1]:8100/model/chat/completions",
    ):
        path.write_text(
            f"MODEL_PROVIDER={provider}\nSYNTHETIC_MODEL=demo-a\nSYNTHETIC_REASONING_EFFORT=medium\n"
            f"LITELLM_URL={external}\nLOCAL_LITELLM_URL={local}\nLOCAL_LITELLM_MODEL=demo-b\n",
            encoding="utf-8",
        )
        result = Settings(_env_file=path)
        monkeypatch.setattr(model_gateway, "settings", result)
        return result

    return make


def test_change_only_environment_and_validate_actual_transport(config, monkeypatch):
    actual = []

    def send(client, request, **kwargs):
        actual.append((str(request.url), json.loads(request.content)))
        return httpx.Response(
            200, request=request, json={"choices": [{"message": {"content": '{"extractions":[]}'}}]}
        )

    monkeypatch.setattr(httpx.Client, "send", send)
    config("openrouter")
    assert route_for("personal") is None and route_for("deidentified") is None
    original = Gateway(route_for("synthetic"), "synthetic")
    original.complete("Тест")
    assert actual[0][0] == "https://gateway.invalid/prefix/v2/chat/completions"
    assert actual[0][1]["model"] == "demo-a" and actual[0][1]["reasoning_effort"] == "medium"
    config("local")
    with pytest.raises(GatewayError):
        original.complete("Недопустимый повтор")
    assert route_for("personal") is None
    with pytest.raises(GatewayError, match="blocked"):
        Gateway(route_for("deidentified"), "personal").complete("Передача запрещена")
    for kind in ("deidentified", "synthetic"):
        route = route_for(kind)
        assert route.local
        Gateway(route, kind).complete("Тест")
        assert actual[-1][0] == "http://[::1]:8100/model/chat/completions"
        assert actual[-1][1]["model"] == "demo-b" and "reasoning_effort" not in actual[-1][1]
    assert len(actual) == 3
    config("disabled")
    assert not any(route_for(kind) for kind in ("personal", "deidentified", "synthetic"))
    with pytest.raises(ValidationError):
        config("typo")


def test_no_fallback_or_reuse_of_external_proxy(config):
    config("local", local="http://127.0.0.1:8877/lab/v2/")
    assert route_for("synthetic").url == "http://127.0.0.1:8877/lab/v2/"
    config("local", local="http://127.0.0.1:8877/lab/custom-generation")
    assert route_for("synthetic").url == "http://127.0.0.1:8877/lab/custom-generation"
    config("local", local="")
    assert route_for("synthetic") is None
    config("openrouter", external="")
    assert route_for("synthetic") is None
    config("local", external="http://localhost:8100/other")
    assert route_for("personal") is None and route_for("synthetic") is None
    config("local", local="https://outside.invalid/v1")
    assert route_for("deidentified") is None
    config("openrouter", external="http://outside.invalid/v1")
    assert route_for("synthetic") is None
    assert route_for("unknown") is None


def test_any_routing_change_invalidates_queued_consent(client, session, engine, monkeypatch):
    upload(client, "Бессонница.")
    work(engine)
    patient = session.query(Patient).one()
    monkeypatch.setattr(settings, "litellm_url", "https://demo.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "former-model")
    run = enqueue(session, patient, use_model=True)
    job = run.id
    session.commit()
    assert run.report["route_revision"] == route_revision(route_for("synthetic"))
    monkeypatch.setattr(settings, "litellm_model", "new-model")
    monkeypatch.setattr(Gateway, "complete", lambda *_: pytest.fail("Повторный вызов не подтверждён"))
    work(engine)
    session.expire_all()
    result = session.get(IngestionRun, job)
    assert result.status == "failed" and result.report["reason"] == "route_changed"
