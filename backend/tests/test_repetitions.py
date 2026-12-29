"""Повторы остаются гипотезами о тексте вплоть до индивидуальной сверки врачом."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.model_gateway import Gateway
from app.models import Account, IngestionRun, Patient

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
COMPARE = BASE + "/comparisons"
VIEW = BASE + "/facts"


def test_identical_text_with_distinct_visit_dates_is_preserved(client, engine):
    phrase = "Пульс 78 уд/мин."
    for day in ("01", "02", "02"):
        upload(client, phrase, f"консультация 2025-03-{day}.txt")
    work(engine)
    data = client.get(VIEW).json()
    assert len(client.get(BASE + "/files").json()) == 2
    assert [f["date"] for f in data["facts"]] == ["2025-03-01", "2025-03-02"]
    assert len(data["comparisons"]) == 1
    assert len({f["sources"][0]["doc_id"] for f in data["facts"]}) == 2
    upload(client, phrase, "переименованная копия.txt")
    assert len(client.get(BASE + "/files").json()) == 2


def test_shared_fact_with_two_quotes_is_never_relabelled_by_comparison(client, engine):
    upload(client, "Бессонница. Первая запись.")
    upload(client, "Бессонница. Вторая запись.", "осмотр психиатра 2025-03-10.txt")
    work(engine)
    view = client.get(VIEW).json()
    (item,) = view["facts"]
    (group,) = view["comparisons"]
    assert len(item["sources"]) == 2 and len(group["entries"]) == 2
    client.post(
        COMPARE + "/review", json={"group_id": group["id"], "decision": "unresolved"}
    ).raise_for_status()
    (current,) = client.get(VIEW).json()["facts"]
    assert current["sources"] == item["sources"] and current["status"] == "unconfirmed"


def test_do_not_count_same_event_twice_for_model(client, session, pair, tmp_path, monkeypatch):
    from .test_hypotheses import _load

    _load(session, tmp_path)
    ids = []
    for fact in pair["facts"]:
        response = client.post(f"/api/facts/{fact['id']}/review", json={"status": "confirmed"})
        response.raise_for_status()
        ids.append(response.json()["id"])
    item = client.get("/api/guidelines").json()[0]
    request = {"fact_ids": ids, "guideline_ids": [item["id"]]}
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "test")
    calls = []

    def fake(self, prompt, **kwargs):
        calls.append(prompt)
        return '{"suggestions":[]}'

    monkeypatch.setattr(Gateway, "complete", fake)
    for decision in ("same_event", "unresolved", "separate"):
        (group,) = client.get(VIEW).json()["comparisons"]
        client.post(
            COMPARE + "/review",
            json={"group_id": group["id"], "decision": decision, "revision": group.get("revision")},
        ).raise_for_status()
        result = client.post(BASE + "/hypotheses/suggest", json=request)
        assert result.status_code == (200 if decision == "separate" else 409)
    assert len(calls) == 1


@pytest.fixture
def pair(client, engine):
    for i, intro in enumerate(["Начальная запись", "Повторный визит"], 1):
        upload(client, intro + ". Принимаю сертралин 50 мг.", f"беседа 2025-03-0{i}.txt")
    work(engine)
    return client.get(VIEW).json()


def test_same_words_preserve_sources_versions_and_courses(client, engine, pair):
    (group,) = pair["comparisons"]
    assert group["kind"] == "wording" and len(group["entries"]) == 2
    assert len(pair["facts"]) == 2
    assert all(not f["batch_eligible"] for f in pair["facts"])
    refs = [{"id": x["id"], "version": x["version"]} for x in pair["facts"]]
    assert client.post(VIEW + "/accept", json={"facts": refs}).status_code == 409
    payload = {"group_id": group["id"], "decision": "same_event"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(client.post, COMPARE + "/review", json=payload) for _ in range(2)]
        assert sorted(c.result().status_code for c in calls) == [200, 409]
    current = client.get(VIEW).json()
    assert current["courses"] == pair["courses"]
    assert [(f["id"], f["status"], f["sources"]) for f in current["facts"]] == [
        (f["id"], f["status"], f["sources"]) for f in pair["facts"]
    ]
    reviewed = current["comparisons"][0]
    assert reviewed["reviewer"] == "врач" and reviewed["decision"] == "same_event"
    response = client.post(
        COMPARE + "/review", json={**payload, "revision": reviewed["revision"], "decision": "separate"}
    )
    response.raise_for_status()
    run = client.post(BASE + "/extract", json={})
    run.raise_for_status()
    work(engine)
    assert client.get(VIEW).json()["comparisons"][0]["decision"] == "separate"
    upload(client, "Новый визит. Принимаю сертралин 50 мг.", "беседа 2025-03-04.txt")
    work(engine)
    (reopened,) = client.get(VIEW).json()["comparisons"]
    assert "decision" not in reopened and len(reopened["entries"]) == 3
    assert client.post(COMPARE + "/review", json=payload).status_code == 409
    assert len([r for r in client.get(BASE + "/runs").json() if r["kind"] == "comparison_review"]) == 2


def test_new_action_or_changed_value_is_not_a_repeat(client, engine):
    for n, text in enumerate(
        [
            "Принимаю сертралин 50 мг.",
            "Я пью Золофт по 50 мг.",
            "Принимаю сертралин 100 мг.",
            "Не принимаю сертралин 50 мг.",
            "Назначен сертралин 50 мг.",
            "Принимаю сертралин 50 мг на ночь.",
            "Принимаю сертралин 50 мг с 01.03.2025.",
            "Врач: Принимаю сертралин 50 мг.",
            "У матери назначен сертралин 50 мг.",
        ],
        1,
    ):
        upload(client, text, f"беседа 2025-03-{n:02}.txt")
    work(engine)
    data = client.get(VIEW).json()
    (group,) = data["comparisons"]
    assert group["kind"] == "similar"
    ids = {entry["fact_id"] for entry in group["entries"]}
    assert {f["date"] for f in data["facts"] if f["id"] in ids} == {"2025-03-01", "2025-03-02"}


def test_two_occurrences_in_one_record_and_metadata_change(client, engine):
    upload(client, "Повторено. Пульс 70 уд/мин. Пульс 70 уд/мин.")
    work(engine)
    before = client.get(VIEW).json()
    (group,) = before["comparisons"]
    assert len(before["facts"]) == 2 and len(group["entries"]) == 2
    assert len({f["sources"][0]["start"] for f in before["facts"]}) == 2
    fid = before["facts"][0]["id"]
    client.post(
        f"/api/facts/{fid}/review", json={"status": "corrected", "changes": {"amount": 72}}
    ).raise_for_status()
    after = client.get(VIEW).json()
    assert not after["comparisons"] and {f["amount"] for f in after["facts"]} == {70, 72}


def test_remove_and_restore_never_point_at_missing_source(client, engine, pair):
    key = pair["comparisons"][0]["id"]
    (one, two) = client.get(BASE + "/files").json()
    path = "/api/files/" + one["id"]
    client.post(path + "/retract", json={"reason": "Проверка"}).raise_for_status()
    assert not client.get(VIEW).json()["comparisons"]
    assert client.post(COMPARE + "/assist", json={"group_id": key, "left": 0, "right": 1}).status_code == 409
    client.post(path + "/restore").raise_for_status()
    assert len(client.get(VIEW).json()["comparisons"]) == 1
    client.post(
        path + "/delete", json={"reason": "Проверка", "confirm_name": one["file_name"]}
    ).raise_for_status()
    assert not client.get(VIEW).json()["comparisons"]
    assert client.get(BASE + "/files").json()[0]["id"] == two["id"]


def test_model_needs_both_original_quotes_and_never_decides(client, session, monkeypatch, pair):
    payload = {"group_id": pair["comparisons"][0]["id"], "left": 0, "right": 1}
    url = COMPARE + "/assist"
    assert client.post(url, json=payload).status_code == 422
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "test")
    reply = {
        "assessment": "retrospective",
        "first": "Принимаю сертралин 50 мг",
        "second": "Выдуманная цитата",
    }

    def ask(self, prompt, **kwargs):
        assert "ClinicTest" not in prompt and "беседа 2025" not in prompt
        return json.dumps(reply)

    monkeypatch.setattr(Gateway, "complete", ask)
    assert "error" in client.post(url, json=payload).json()
    reply["second"] = reply["first"]
    assert client.post(url, json=payload).json()["assessment"] == "unclear"
    reply.update(second="Повторный визит. Принимаю сертралин 50 мг", assessment="new_observation")
    assert client.post(url, json=payload).json()["assessment"] == "new_observation"
    assert client.get(VIEW).json()["comparisons"] == pair["comparisons"]
    assert all(
        "сертралин" not in str(r.report)
        for r in session.scalars(select(IngestionRun).where(IngestionRun.kind == "comparison_assist"))
    )
    session.add(Patient(code="Foreign", data_class="deidentified"))
    session.commit()
    assert client.post("/api/patients/Foreign/comparisons/assist", json=payload).status_code == 409
    session.scalar(select(Account)).role = "expert"
    session.commit()
    assert client.post("/api/patients/Foreign/comparisons/assist", json=payload).status_code == 404


def test_change_during_analysis_invalidates_result(client, engine, pair, monkeypatch):
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "test")
    payload = {"group_id": pair["comparisons"][0]["id"], "left": 0, "right": 1}

    def ask(self, prompt, **kwargs):
        with Session(engine) as db, db.begin():
            p = db.scalar(select(Patient))
            db.add(
                IngestionRun(
                    patient_id=p.id,
                    kind="comparison_review",
                    status="done",
                    agent="Второй",
                    finished_at=datetime.now(UTC),
                    report={"group_id": payload["group_id"], "decision": "separate", "count": 2},
                )
            )
        return json.dumps(
            {
                "assessment": "unclear",
                "first": "Принимаю сертралин 50 мг",
                "second": "Принимаю сертралин 50 мг",
            }
        )

    monkeypatch.setattr(Gateway, "complete", ask)
    assert "изменились" in client.post(COMPARE + "/assist", json=payload).json()["error"]


def test_confirming_facts_does_not_reopen_same_comparison(client, engine, pair):
    (group,) = pair["comparisons"]
    payload = {"group_id": group["id"], "decision": "separate"}
    revision = client.post(COMPARE + "/review", json=payload).raise_for_status().json()["revision"]
    assert client.post(COMPARE + "/review", json={**payload, "revision": revision}).status_code == 409
    for original in pair["facts"]:
        path = f"/api/facts/{original['id']}/review"
        result = client.post(path, json={"status": "confirmed"}).raise_for_status().json()
        current = client.get(VIEW).json()
        (checked,) = current["comparisons"]
        assert checked["id"] == group["id"] and checked["decision"] == "separate"
        assert checked["revision"] == revision
        assert result["id"] in [r["fact_id"] for r in checked["entries"]]
        assert (
            client.post(f"/api/facts/{result['id']}/review", json={"status": "confirmed"}).status_code == 409
        )
        assert len(client.get(f"/api/facts/{result['id']}/versions").json()) == 2
    assert len([r for r in client.get(BASE + "/runs").json() if r["kind"] == "comparison_review"]) == 1
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    after = client.get(VIEW).json()
    assert after["comparisons"] == current["comparisons"]
    assert all(f["status"] == "confirmed" for f in after["facts"])
    before = after["facts"][0]
    client.post(
        f"/api/facts/{before['id']}/review", json={"status": "corrected", "changes": {"dose": "100 мг"}}
    ).raise_for_status()
    changed = client.get(VIEW).json()
    assert not changed["comparisons"] and sorted(f["dose"] for f in changed["facts"]) == ["100 мг", "50 мг"]


def test_rejected_then_reinstated_opens_new_comparison(client, pair):
    (group,) = pair["comparisons"]
    client.post(
        COMPARE + "/review", json={"group_id": group["id"], "decision": "same_event"}
    ).raise_for_status()
    fact = pair["facts"][0]
    reviewed = (
        client.post(f"/api/facts/{fact['id']}/review", json={"status": "rejected"}).raise_for_status().json()
    )
    assert not client.get(VIEW).json()["comparisons"]
    path = f"/api/facts/{reviewed['id']}/review"
    assert client.post(path, json={"status": "rejected"}).status_code == 409
    client.post(path, json={"status": "confirmed", "note": "Пересмотрено по источнику"}).raise_for_status()
    (current,) = client.get(VIEW).json()["comparisons"]
    assert current["id"] != group["id"] and not current.get("decision")


def test_legacy_repeated_acceptance_uses_last_compatible_decision(client, session, pair):
    from app.facts.repository import save_version
    from app.models import Fact

    group = pair["comparisons"][0]

    def decide(group, choice):
        data = {"group_id": group["id"], "revision": group.get("revision"), "decision": choice}
        return client.post(COMPARE + "/review", json=data).raise_for_status().json()["revision"]

    def old_confirm(key):
        fact = session.get(Fact, key)
        run = IngestionRun(
            patient_id=fact.patient_id,
            kind="fact_review",
            status="done",
            agent="врач",
            finished_at=datetime.now(UTC),
            report={"status": "confirmed", "changed_fields": []},
        )
        session.add(run)
        session.flush()
        saved = save_version(
            session,
            run,
            fact.logical_key,
            fact.data_class,
            {**fact.value, "reviewer": "врач"},
            fact.sources,
            fact,
            status="confirmed",
        )
        session.commit()
        return str(saved.id)

    first = decide(group, "same_event")
    a, b = [item["id"] for item in pair["facts"]]
    a = old_confirm(a)
    b = old_confirm(b)
    second = client.get(VIEW).json()["comparisons"][0]
    assert second["revision"] == first and second["decision"] == "same_event"
    latest = decide(second, "separate")
    for _ in range(4):
        a = old_confirm(a)
    b = old_confirm(b)
    (current,) = client.get(VIEW).json()["comparisons"]
    assert current["revision"] == latest and current["decision"] == "separate"
    assert {e["fact_id"] for e in current["entries"]} == {a, b}
    assert decide(current, "unresolved") == client.get(VIEW).json()["comparisons"][0]["revision"]
    assert len([r for r in client.get(BASE + "/runs").json() if r["kind"] == "comparison_review"]) == 3


def test_repeated_decision_does_not_cross_corrected_values(client, pair):
    group = pair["comparisons"][0]
    client.post(
        COMPARE + "/review", json={"group_id": group["id"], "decision": "separate"}
    ).raise_for_status()
    for item in pair["facts"]:
        path = f"/api/facts/{item['id']}/review"
        client.post(path, json={"status": "corrected", "changes": {"dose": "100 мг"}}).raise_for_status()
    (changed,) = client.get(VIEW).json()["comparisons"]
    assert changed["id"] != group["id"] and not changed.get("decision")
