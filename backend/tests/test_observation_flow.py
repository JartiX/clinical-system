"""Проверка измерений, цитат и решений через API и БД на вымышленных материалах."""

import json
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.facts.overview import overview
from app.ingest.pipeline import IncomingFile, ingest_files
from app.model_gateway import Gateway
from app.models import Patient
from app.rdf.export import export_patient, validate_graph

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
URL = BASE + "/facts"


def test_observation_cases(session, content):
    cases = json.loads(
        (Path(__file__).parent / "fixtures" / "observation_cases.json").read_text(encoding="utf-8")
    )
    labels = {"Интервал QT": "QT", "Интервал QTc": "QTc", "Расчётный QTc по Базетту": "QTc"}
    matched = 0
    for case in cases:
        title = "беседа" if case["doc_type"] == "interview_transcript" else "консультация"
        doc = IncomingFile(f"{title} {case['date']}.txt", case["text"].encode())
        ingest_files(session, case["id"], [doc], data_class="synthetic", content=content)
        session.commit()
        view = overview(session, session.scalar(select(Patient).where(Patient.code == case["id"])))
        assert not view["failed"] and not view["pending"]
        facts = [f for f in view["facts"] if f["fact_type"] == "measurement" and f.get("amount") is not None]
        for f in facts:
            assert f["sources"] and "ecg_block" not in f
            for src in f["sources"]:
                assert case["text"][src["start"] : src["end"]] == src["quote"] != ""
        for exp in case["expected"]:
            for f in facts:
                amount, unit = f["amount"], f["unit"]
                if unit == "уд/мин":
                    unit = "/мин"
                if unit == "с" and exp["label"] == "QT":
                    amount, unit = amount * 1000, "мс"
                if (
                    labels.get(f["label"], f["label"]) == exp["label"]
                    and amount == exp["amount"]
                    and unit == exp["unit"]
                    and f["date"] == exp["date"]
                    and bool(f.get("derived")) == bool(exp.get("derived"))
                    and f.get("reference_status") == exp.get("reference_status")
                ):
                    break
            else:
                raise AssertionError((case["id"], exp, facts))
            if exp.get("derived"):
                # Для расчёта основания могут быть разными предложениями одного фрагмента.
                start = min(s["start"] for s in f["sources"])
                end = max(s["end"] for s in f["sources"])
                assert exp["evidence"] in case["text"][start:end]
            else:
                assert any(exp["evidence"] in s["quote"] for s in f["sources"]), (case["id"], f)
            facts.remove(f)
            matched += 1
        # В двух бланках есть и указанное значение, и отдельно помеченный расчёт.
        if case["id"] in {"ecg_direct", "ecg_pair"}:
            (derived,) = facts
            assert derived["calculation"] == "bazett" and derived["derived"]
            assert derived["amount"] == {"ecg_direct": 421, "ecg_pair": 416}[case["id"]]
        else:
            assert not facts, (case["id"], facts)
        assert validate_graph(export_patient(session, case["id"]))["conforms"]
    assert matched == 34 and len(cases) == 18


def test_measurement_recalculation_on_review(client, engine):
    upload(
        client, "ЭКГ от 06.05.2025:\nЧСС | 75 | уд/мин\nQT/QTc | 400/440 | мс\n\nКалий 5,6 ммоль/л (3,5–5,5)."
    )
    work(engine)

    def facts():
        return {f["code"]: f for f in client.get(URL).json()["facts"]}

    def decide(fact, **body):
        return client.post(f"/api/facts/{fact['id']}/review", json=body)

    first = facts()
    assert first["76635-2"]["amount"] == 447 and first["8636-3"]["amount"] == 440
    assert len(first["76635-2"]["sources"]) == 3
    assert not first["local:potassium"]["batch_eligible"]
    assert first["local:potassium"]["reference_status"] == "above"
    assert decide(first["76635-2"], status="corrected", changes={"amount": 300}).status_code == 422
    decide(first["local:potassium"], status="corrected", changes={"amount": 5.5}).raise_for_status()
    assert facts()["local:potassium"]["reference_status"] == "within"
    decide(first["8867-4"], status="corrected", changes={"amount": 60}).raise_for_status()
    updated = facts()
    assert updated["76635-2"]["input_corrected"]
    assert updated["76635-2"]["amount"] == 400 and updated["76635-2"]["id"] != first["76635-2"]["id"]
    assert updated["8636-3"]["id"] == first["8636-3"]["id"]
    decide(updated["8867-4"], status="rejected").raise_for_status()
    assert "76635-2" not in facts() and "8636-3" in facts()
    decide(updated["local:potassium"], status="corrected", changes={"unit": "мг/л"}).raise_for_status()
    assert facts()["local:potassium"]["reference_status"] == "unknown"


def test_different_references_and_endpoints_are_not_one_observation(client, engine):
    upload(client, "Глюкоза 5,8 ммоль/л (3,4–5,5).\nГлюкоза 5,8 ммоль/л (3,8–6,0).")
    work(engine)
    result = client.get(URL).json()
    assert sorted(f["reference_status"] for f in result["facts"]) == ["above", "within"]
    assert not result["comparisons"]


def test_qualitative_ecg_review_has_no_assumed_number(client, engine):
    upload(client, "ЭКГ: синусовый ритм.")
    work(engine)
    (fact,) = client.get(URL).json()["facts"]
    assert fact["qualitative"] and "amount" not in fact
    client.post(
        f"/api/facts/{fact['id']}/review", json={"status": "corrected", "changes": {"uncertain": True}}
    ).raise_for_status()
    (new,) = client.get(URL).json()["facts"]
    assert new["qualitative"] and new["uncertain"] and new.get("amount") is None


def test_enrichment_preserves_original_and_validated_answer(client, engine, monkeypatch):
    utterance = "Каждое утро я принимаю сертралин"
    first = "Врач: Сертралин 50 мг принимаете?"
    reply = "Да, по двадцать пять миллиграммов утром"
    quote = first + "\nПациент: " + reply
    upload(client, utterance + ".\n" + quote + ".", "беседа 2025-03-10.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "demo")
    base = {
        "author": "patient",
        "subject": "patient",
        "label": "Сертралин",
        "intent": "actual",
        "action": "taking",
    }
    answer = {
        "extractions": [
            {"medication": utterance, "medication_attributes": {**base, "frequency": "Каждое утро"}},
            {
                "medication": quote,
                "medication_attributes": {
                    **base,
                    "assertion": reply,
                    "dose": "двадцать пять миллиграммов",
                    "frequency": "утром",
                },
            },
        ]
    }
    monkeypatch.setattr(Gateway, "complete", lambda *_: json.dumps(answer, ensure_ascii=False))
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    view = client.get(URL).json()
    assert not view["failed"] and not view["courses"]
    assert len(view["facts"]) == 2
    link = next(f for f in view["facts"] if f["source_method"] == "model")
    assert [s["quote"] for s in link["sources"]] == [first, "Пациент: " + reply]
    assert link["dose"] == "25 мг" and "_assertion_start" not in link
    item = next(f for f in view["facts"] if f["source_method"] == "rules")
    assert not item.get("frequency") and item["model_suggestion"] == {"frequency": "каждое утро"}
    assert item["review_reason"] == "meaning" and not item["batch_eligible"]
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    assert client.get(URL).json()["facts"] == view["facts"]
    path = f"/api/facts/{item['id']}/review"
    body = {"status": "corrected", "changes": item["model_suggestion"]}
    assert client.post(path, json=body).status_code == 422
    client.post(path, json={**body, "verified_context": True}).raise_for_status()
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    checked = client.get(URL).json()
    (saved,) = [f for f in checked["facts"] if f["status"] == "corrected"]
    assert (
        saved["frequency"] == "каждое утро" and "model_suggestion" not in saved and len(checked["facts"]) == 2
    )


def test_repeated_readings_retain_coordinates_versions_and_decisions(client, engine):
    text = "Пульс 75 уд/мин, повторно 75 уд/мин, повторно 80 уд/мин.\nАД 145/90, повторно 130/85 мм рт. ст."
    upload(client, text)
    work(engine)
    facts = client.get(URL).json()["facts"]
    assert len(facts) == 7
    pulse = [f for f in facts if f["code"] == "local:pulse"]
    assert [f["amount"] for f in pulse] == [75, 75, 80]
    assert len({f["start"] for f in pulse}) == 3
    for f in facts:
        for s in f["sources"]:
            assert text[s["start"] : s["end"]] == s["quote"]
    assert [s["quote"] for s in pulse[1]["sources"]] == ["Пульс", "75 уд/мин"]
    client.post(f"/api/facts/{pulse[1]['id']}/review", json={"status": "rejected"}).raise_for_status()
    before = client.get(URL).json()["facts"]
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    assert before == client.get(URL).json()["facts"]
    assert [f["status"] for f in before if f["code"] == "local:pulse"] == [
        "unconfirmed",
        "rejected",
        "unconfirmed",
    ]


def test_new_context_survives_local_refresh_and_manual_review(client, engine, monkeypatch):
    intro = "Дальше о моём напарнике."
    statement = "Он принимает сертралин 50 мг"
    schedule = "По рабочим дням после завтрака"
    own = schedule + " я принимаю метформин 500 мг"
    upload(client, f"Пациент: {intro} {statement}.\nПациент: {own}.", "беседа 2025-03-10.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "demo")
    common = {"author": "patient", "intent": "actual", "action": "taking"}
    answer = {
        "extractions": [
            {
                "medication": statement,
                "medication_attributes": dict(
                    common, subject="other", label="Сертралин", dose="50 мг", subject_context=intro
                ),
            },
            {
                "medication": own,
                "medication_attributes": dict(
                    common, subject="patient", label="Метформин", dose="500 мг", frequency=schedule
                ),
            },
        ]
    }
    monkeypatch.setattr(Gateway, "complete", lambda *_: json.dumps(answer, ensure_ascii=False))
    for mode in [True, False]:
        client.post(BASE + "/extract", json={"use_model": mode}).raise_for_status()
        work(engine)
        view = client.get(URL).json()
        assert len(view["facts"]) == 2 and not view["courses"]
        other, own_fact = view["facts"]
        assert other["model_subject"] == "other" and other["review_reason"] == "subject"
        assert [s["quote"] for s in other["sources"]] == [intro, statement]
        assert all(not f["batch_eligible"] for f in view["facts"])
        assert own_fact["model_suggestion"] == {"frequency": schedule.lower()}
        assert own_fact["review_reason"] == "meaning" and not own_fact.get("frequency")
        assert client.get(URL + "?verified_only=true").json()["facts"] == []
    client.post(f"/api/facts/{other['id']}/review", json={"status": "rejected"}).raise_for_status()
    url = f"/api/facts/{own_fact['id']}/review"
    decision = {"status": "corrected", "changes": own_fact["model_suggestion"]}
    assert client.post(url, json=decision).status_code == 422
    client.post(url, json={**decision, "verified_context": True}).raise_for_status()
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    view = client.get(URL).json()
    assert len(view["courses"]) == 1
    other, saved = view["facts"]
    assert other["status"] == "rejected" and saved["status"] == "corrected"
    assert saved["frequency"] == schedule.lower() and not saved.get("model_suggestion")
    assert not other.get("model_subject") and len(view["facts"]) == 2
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    again = client.get(URL).json()["facts"]
    assert again == view["facts"]
    assert [s["quote"] for s in again[0]["sources"]] == [intro, statement]


def test_same_drug_same_dose_different_subjects_are_independent(client, engine):
    text = "Пациент: Сначала о соседке. Она принимает метформин 500 мг. Я принимаю метформин 500 мг."
    upload(client, text, "беседа 2025-03-10.txt")
    work(engine)
    view = client.get(URL).json()
    other, own = view["facts"]
    assert other["review_reason"] == "subject" and not own.get("review_reason")
    assert view["courses"][0]["fact_ids"] == [own["id"]]
    client.post(f"/api/facts/{other['id']}/review", json={"status": "rejected"}).raise_for_status()
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    view = client.get(URL).json()
    assert [f["status"] for f in view["facts"]] == ["rejected", "unconfirmed"]
    assert view["courses"][0]["fact_ids"] == [own["id"]]


def test_upgrade_keeps_rejection_of_previously_named_repeat(client, engine, monkeypatch):
    from app.extraction.rules import extract

    def before_series(*args):
        facts = extract(*args)
        for f in facts:
            f.pop("measurement_position", None)
            f.pop("evidence", None)
        return facts

    with monkeypatch.context() as patch:
        patch.setattr("app.extraction.pipeline.extract", before_series)
        upload(client, "Пульс 75 уд/мин, повторно пульс 80 уд/мин.")
        work(engine)
        second = next(f for f in client.get(URL).json()["facts"] if f["amount"] == 80)
        client.post(f"/api/facts/{second['id']}/review", json={"status": "rejected"}).raise_for_status()
        old_id = next(f["id"] for f in client.get(URL).json()["facts"] if f["amount"] == 80)
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    facts = client.get(URL).json()["facts"]
    assert len(facts) == 2
    assert [(f["id"], f["status"]) for f in facts if f["amount"] == 80] == [(old_id, "rejected")]
