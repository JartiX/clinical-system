"""Проверка опросников на синтетических строках, загруженных из таблиц."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.files import retract_file
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Fact, IngestionRun

from . import test_facts_api
from .conftest import make_form_xlsx, scale_labels

client = test_facts_api.client

BASE = "/api/patients/Scale/measurements"


def load(session, content, *, patient="Scale", code="PHQ9", missing=False):
    answers = {(code, n): scale_labels(content, code)[0] for n in content.instruments[code].items}
    if missing:
        answers.pop((code, 1))
    form = make_form_xlsx(content, [{"ts": 46000.0, "name": "П1", "answers": answers}], [code])
    ingest_files(
        session, patient, [IncomingFile("опросник.xlsx", form)], data_class="synthetic", content=content
    )
    session.commit()


def test_preserves_answers_sources_and_records_reassessment(client, session, content):
    load(session, content)
    (first,) = client.get(BASE).json()
    assert first["can_confirm"]
    path = f"{BASE}/{first['id']}/review"
    decision = {"version": first["version"], "status": "confirmed"}
    for extra in ({"reviewer": "другой"}, {"total": 11}, {"status": "corrected"}):
        assert client.post(path, json=decision | extra).status_code == 422
    assert client.post(path, json=decision | {"version": 999}).status_code == 409
    accepted = client.post(path, json=decision)
    accepted.raise_for_status()
    assert client.post(path, json=decision).status_code == 409
    (second,) = client.get(BASE).json()
    assert second["id"] == accepted.json()["id"] != first["id"]
    assert second["confirmation_status"] == "confirmed"
    assert second["value"]["reviewer"] == "врач"
    assert second["value"]["total"] == 0
    assert first["value"]["items"] == second["value"]["items"]
    assert first["sources"] == second["sources"]
    path = f"{BASE}/{second['id']}/review"
    reject = {"version": 2, "status": "rejected", "note": "   "}
    assert client.post(path, json=reject).status_code == 422
    client.post(path, json=reject | {"note": "Выбрана неверная строка"}).raise_for_status()
    (third,) = client.get(BASE).json()
    assert third["value"]["review_note"] == "Выбрана неверная строка"
    path = f"{BASE}/{third['id']}/review"
    assert client.post(path, json=decision | {"version": 3}).status_code == 422
    client.post(path, json=decision | {"version": 3, "note": "Строка сверена повторно"}).raise_for_status()

    # Запросы API фиксируют решения в другой сессии. Перечитываем и загруженную при импорте версию.
    versions = list(session.scalars(select(Fact).order_by(Fact.version).execution_options(populate_existing=True)))
    assert [f.is_current for f in versions] == [False, False, False, True]
    assert [f.supersedes_id for f in versions[1:]] == [f.id for f in versions[:-1]]
    assert [f.confirmation_status for f in versions] == ["unconfirmed", "confirmed", "rejected", "confirmed"]
    for fact in versions[1:]:
        run = session.get(IngestionRun, fact.ingestion_run_id)
        assert run.kind == "measurement_review" and run.agent == "врач"
        assert run.report == {"status": fact.confirmation_status, "version": fact.version}


@pytest.mark.parametrize("case", ["missing", "issue", "wrong_sum", "wrong_score", "demo"])
def test_invalid_measurements_can_only_be_rejected(client, session, content, case):
    load(session, content, missing=case == "missing", code="PRIMARY" if case == "demo" else "GAD7")
    fact = session.scalar(select(Fact))
    if case == "issue":
        fact.value = {**fact.value, "issues": ["Сумма в таблице не совпала"]}
    if case == "wrong_sum":
        fact.value = {**fact.value, "total": 12}
    if case == "wrong_score":
        items = [dict(item, score=1) for item in fact.value["items"]]
        fact.value = {**fact.value, "items": items, "total": len(items)}
    session.commit()
    assert not client.get(BASE).json()[0]["can_confirm"]
    path = f"{BASE}/{fact.id}/review"
    assert client.post(path, json={"status": "confirmed", "version": 1}).status_code == 422
    client.post(path, json={"status": "rejected", "version": 1, "note": "Нужна сверка"}).raise_for_status()


def test_checks_patient_and_serializes_competing_decisions(client, session, content):
    load(session, content, code="GAD7")
    load(session, content, patient="Other")
    (fact,) = client.get(BASE).json()
    path = f"{BASE}/{fact['id']}/review"
    body = {"version": 1, "status": "confirmed"}
    assert client.post(path.replace("/Scale/", "/Other/"), json=body).status_code == 404
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [
            pool.submit(client.post, path, json=body | {"status": status, "note": "Проверка"})
            for status in ("confirmed", "rejected")
        ]
        assert sorted(job.result(timeout=12).status_code for job in jobs) == [200, 409]
    (result,) = client.get(BASE).json()
    assert result["version"] == 2


def test_retracted_source_invalidates_review(client, session, content):
    load(session, content)
    fact = session.scalar(select(Fact))
    retract_file(session, fact.sources[0].fragment.document.source_file_id, "Дубликат", "врач")
    session.commit()
    assert not client.get(BASE).json()
    assert (
        client.post(f"{BASE}/{fact.id}/review", json={"version": 1, "status": "confirmed"}).status_code == 409
    )
    assert not session.scalar(select(IngestionRun).where(IngestionRun.kind == "measurement_review"))


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("text", "Текст пункта 1"),
        ("score", "балл пункта 1"),
        ("answer_scale", "Шкала ответов"),
        ("total", "сумму баллов"),
        ("instrument_version", "Не найдена версия"),
    ],
)
def test_unverifiable_results_explain_the_reason_without_changing_answers(
    client, session, content, field, message
):
    load(session, content)
    fact = session.scalar(select(Fact))
    value = dict(fact.value)
    if field in {"text", "score"}:
        entry = dict(value["items"][0])
        entry[field] = "Условная подпись" if field == "text" else 3
        value["items"] = [entry, *value["items"][1:]]
    else:
        value[field] = 900
    fact.value = value
    session.commit()
    (view,) = client.get(BASE).json()
    assert not view["can_confirm"] and not view["model_eligible"]
    assert message in view["confirmation_issue"]
    response = client.post(f"{BASE}/{fact.id}/review", json={"version": 1, "status": "confirmed"})
    assert response.status_code == 422 and response.json()["detail"] == view["confirmation_issue"]
    assert client.get(BASE).json()[0]["value"] == value
