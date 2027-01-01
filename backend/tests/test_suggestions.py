"""Проверка исходящего пакета и ответов шлюза на вымышленной карте."""

import json
from datetime import date
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.hypotheses.import_guidelines import import_guidelines
from app.hypotheses.suggestions import prepare, validate
from app.models import Fact, IngestionRun, Patient

from . import test_hypotheses
from .conftest import make_form_xlsx, scale_labels
from .test_facts_api import BASE
from .test_hypotheses import BOARD, LIBRARY, OTHER, _doc, _load

client = test_hypotheses.client
decision = test_hypotheses.decision
URL = BOARD + "/suggest"
CITATION = {"id": "G1", "quote": _doc()["items"][0]["text"]}
PROPOSAL = {
    "kind": "applicability",
    "pro": ["F1"],
    "contra": ["F2"],
    "citations": [CITATION],
    "missing": "context",
}


@pytest.fixture
def proxy(decision, monkeypatch):
    state = SimpleNamespace(
        body={"fact_ids": decision["pro"] + decision["contra"], "guideline_ids": decision["guideline_ids"]},
        prompts=[],
        raw=None,
        proposals=[PROPOSAL],
        during_call=None,
        timeout=False,
    )
    monkeypatch.setattr(settings, "litellm_model", "demo")
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "litellm_key", None)

    def simulate(self, request):
        assert str(request.url) == "https://gateway.invalid/v1/chat/completions"
        state.prompts.append(json.loads(request.content)["messages"][0]["content"])
        if state.timeout:
            raise httpx.ReadTimeout("PRIVATE", request=request)
        if state.during_call:
            state.during_call()
        raw = state.raw if state.raw is not None else json.dumps({"suggestions": state.proposals})
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": raw}}],
                "usage": {"cost": 0.001},
            },
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", simulate)
    return state


def _runs(session):
    return session.scalars(
        select(IngestionRun).where(IngestionRun.kind == "suggestion").order_by(IngestionRun.started_at)
    ).all()


def test_verified_suggestions_are_not_saved_and_send_no_free_text(client, proxy, session):
    for i, key in enumerate(proxy.body["fact_ids"]):
        fact = session.get(Fact, UUID(key))
        fact.value = {
            **fact.value,
            "label": "PRIVATE Иванов",
            "reason": "PRIVATE",
            "dose": "100 мг PRIVATE",
            "review_note": "PRIVATE",
            "author": "PRIVATE",
            "unit": "PRIVATE",
        }
        fact.occurred_precision = "day"
        fact.occurred_start = date(2024, 10, 4 + 7 * i)
    session.commit()
    bad = [
        {"pro": []},
        {"pro": ["F3"]},
        {"pro": ["F2"], "contra": []},
        {"contra": ["F1"]},
        {"contra": ["F99"]},
        {"citations": []},
        {"citations": [{**CITATION, "id": "G2"}]},
        {"citations": [{**CITATION, "quote": "Полный текст"}]},
        {"citations": [CITATION, CITATION]},
        {"status": "accepted"},
        {"title": "Начать лечение 28.12.2026"},
        {"next_step": "100 мг"},
        {"kind": "tolerability"},
        {"kind": "sequence"},
        {"missing": "Увеличить дозу"},
    ]
    proxy.proposals += [{**PROPOSAL, **changes} for changes in bad] + [PROPOSAL, None]
    response = client.post(URL, json=proxy.body)
    response.raise_for_status()
    result = response.json()
    (prompt,) = proxy.prompts
    assert not any(
        v in prompt
        for v in (
            "PRIVATE",
            "Иванов",
            "Тремора нет",
            "ClinicTest",
            "2024",
            "100 мг",
            *proxy.body["fact_ids"],
            *proxy.body["guideline_ids"],
        )
    )
    packet = json.loads(prompt.split("Данные:\n", 1)[1])
    assert [r["day"] for r in packet["facts"].values()] == [0, 7]
    assert packet["facts"]["F1"]["code"] == "insomnia"
    assert packet["facts"]["F2"]["negated"]
    assert packet["guidelines"]["G1"]["text"] == CITATION["quote"]
    assert packet["guidelines"]["G1"]["comment"] == _doc()["items"][0]["comment"]
    assert result["discarded"] == len(bad) + 2
    (draft,) = result["suggestions"]
    assert draft["status"] == "proposed" and draft["origin"] == "model" and draft["rationale"] == ""
    assert draft["pro"] + draft["contra"] == proxy.body["fact_ids"]
    assert draft["guideline_ids"] == proxy.body["guideline_ids"]
    assert client.get(BOARD).json() == []
    (run,) = _runs(session)
    assert run.status == "done" and run.agent == "врач" and run.report["count"] == 1
    assert run.report["discarded"] == result["discarded"]
    assert run.report["model_calls"][0]["cost_usd"] == "0.001"
    assert "PRIVATE" not in repr(run.report) and "suggestions" not in run.report
    saved = client.post(BOARD, json=draft)
    saved.raise_for_status()
    assert saved.json()["author"] == "врач"


def test_reject_stale_wrong_patient_and_excess_input_before_network(client, session, proxy, tmp_path):
    session.add(Patient(code="Other", data_class="synthetic"))
    session.commit()
    assert client.post(OTHER + "/suggest", json=proxy.body).status_code == 409
    for changes in [
        {"fact_ids": []},
        {"guideline_ids": []},
        {"fact_ids": [str(uuid4()) for _ in range(21)]},
        {"guideline_ids": [f"KR789:K00{i}:123456789abc" for i in range(1, 10)]},
        {"fact_ids": proxy.body["fact_ids"] * 2},
        {"prompt": "PRIVATE"},
    ]:
        assert client.post(URL, json={**proxy.body, **changes}).status_code == 422
    _load(session, tmp_path, "2")
    assert client.post(URL, json=proxy.body).status_code == 409
    doc = _doc()
    doc["items"][0]["comment"] = "Я" * 32000
    path = tmp_path / "KR789.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    import_guidelines(session, path)
    session.commit()
    proxy.body["guideline_ids"] = [client.get(LIBRARY).json()[0]["id"]]
    assert client.post(URL, json=proxy.body).status_code == 422
    assert not proxy.prompts and not _runs(session)


def test_failed_calls_are_recorded_and_private(client, session, proxy, monkeypatch):
    for raw in ('{"suggestions":[],"suggestions":[]}', '{"extractions":[]}', "PRIVATE"):
        proxy.raw = raw
        response = client.post(URL, json=proxy.body)
        assert response.status_code == 200 and response.json()["error"]
        assert not response.json()["suggestions"] and "PRIVATE" not in response.text
    proxy.timeout = True
    assert "недоступен" in client.post(URL, json=proxy.body).json()["error"]
    monkeypatch.setattr(settings, "litellm_url", None)
    assert "маршрута" in client.post(URL, json=proxy.body).json()["error"]
    runs = _runs(session)
    assert len(runs) == 5 and all(r.status == "failed" and r.report["count"] == 0 for r in runs)
    assert all(r.report["model_calls"][0]["status"] == "failed" for r in runs[:-1])
    assert runs[-1].report["model_calls"] == []
    assert len(proxy.prompts) == 4 and all("PRIVATE" not in repr(r.report) for r in runs)


def test_fact_replaced_during_gateway_request(client, session, proxy, engine):
    def retire():
        with Session(engine) as db, db.begin():
            db.get(Fact, UUID(proxy.body["fact_ids"][0])).is_current = False

    proxy.during_call = retire
    response = client.post(URL, json=proxy.body)
    assert response.status_code == 200 and "изменились" in response.json()["error"]
    assert response.json()["suggestions"] == [] and client.get(BOARD).json() == []
    assert _runs(session)[0].status == "failed"


def test_only_confirmed_questionnaire_totals_leave_card(client, proxy, content, session):
    codes = ["PHQ9", "GAD7"]
    answers = {
        (code, no): scale_labels(content, code)[3] for code in codes for no in content.instruments[code].items
    }
    data = make_form_xlsx(content, [{"name": "PRIVATE", "ts": 46000, "answers": answers}], codes)
    client.post(
        BASE + "/files", data={"data_class": "synthetic"}, files={"files": ("анкета.xlsx", data)}
    ).raise_for_status()
    path = BASE + "/measurements"
    ids = [row["id"] for row in client.get(path).json()]
    assert len(ids) == 2
    proxy.body["fact_ids"] = ids
    assert client.post(URL, json=proxy.body).status_code == 409
    confirmed = []
    for key in ids:
        response = client.post(
            path + "/" + key + "/review", json={"version": 1, "status": "confirmed", "note": "PRIVATE"}
        )
        response.raise_for_status()
        confirmed.append(response.json()["id"])
    proxy.body["fact_ids"] = confirmed
    client.post(URL, json=proxy.body).raise_for_status()
    (prompt,) = proxy.prompts
    records = json.loads(prompt.split("Данные:\n", 1)[1])["facts"].values()
    assert {(r["term"], r["amount"], r["unit"]) for r in records} == {
        ("PHQ-9", 27, "балл"),
        ("GAD-7", 21, "балл"),
    }
    assert not any(word in prompt for word in ("PRIVATE", "Почти каждый день", "2025-", "review_note"))
    fact = session.get(Fact, UUID(confirmed[0]))
    original = fact.value
    for changes in (
        {"total": 28},
        {"complete": False},
        {"items": original["items"][:-1]},
        {"issues": ["PRIVATE"]},
        {"total": True},
    ):
        fact.value = {**original, **changes}
        session.commit()
        assert client.post(URL, json=proxy.body).status_code == 422
    assert len(proxy.prompts) == 1


def test_measurement_units_and_bounds():
    fact = Fact(
        fact_type="measurement",
        code="1988-5",
        negated=False,
        value={
            "amount": 3.5,
            "unit": "мг/л",
            "comparator": "<",
            "reason": "PRIVATE",
        },
    )
    prompt, records = prepare({"F1": fact}, {})
    assert "PRIVATE" not in prompt
    record = records["F1"]
    assert (record["comparator"], record["amount"], record["unit"]) == ("<", 3.5, "мг/л")
    for value in (
        {"amount": True, "unit": "мг/л"},
        {"amount": 3, "unit": "кг"},
        {"amount": 1, "unit": "PRIVATE"},
        {"amount": 20240101, "unit": "мг/л"},
        {"amount": 3, "unit": "мг/л", "missing": True},
    ):
        fact.value = value
        with pytest.raises(ValueError):
            prepare({"F1": fact}, {})
    fact.code = "70274-6"
    for amount in (22, 14.5, -1):
        fact.value = {"amount": amount, "unit": "балл"}
        with pytest.raises(ValueError):
            prepare({"F1": fact}, {})


def test_tolerability_needs_actual_exposure_and_matching_order():
    facts = {
        "F1": Fact(
            id=uuid4(),
            fact_type="symptom",
            code="tremor",
            negated=False,
            occurred_precision="day",
            occurred_start=date(2025, 2, 2),
            value={},
        ),
        "F2": Fact(
            id=uuid4(),
            fact_type="medication",
            code="N06AB06",
            negated=False,
            occurred_precision="day",
            occurred_start=date(2025, 2, 1),
            value={"intent": "prescription", "action": "prescribed"},
        ),
    }
    items = {"G1": {**_doc()["items"][0], "title": "Учебная КР"}}
    candidate = {**PROPOSAL, "kind": "tolerability", "pro": ["F1", "F2"], "contra": []}

    def check():
        _, records = prepare(facts, items)
        return validate(json.dumps({"suggestions": [candidate]}), records, facts, items)

    assert check() == ([], 1)
    facts["F2"].value = {"intent": "actual", "action": "taking"}
    assert len(check()[0]) == 1
    facts["F2"].occurred_start = date(2025, 2, 3)
    assert check() == ([], 1)
