"""Цитаты из нескольких файлов и история решений на синтетических данных."""

import pytest
from sqlalchemy import select

from app.extraction.pipeline import extract_patient, refresh
from app.facts.repository import as_dict, load_facts, review_fact
from app.facts.schema import Review
from app.files import delete_file, restore_file, retract_file
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Fact, FactSource, Patient, SourceFile


@pytest.mark.parametrize("decision", [None, "confirmed", "rejected"])
def test_base_dictionary_keeps_a_previous_term_at_the_same_position(session, content, monkeypatch, decision):
    from app.extraction.rules import extract

    text = "Беспокоит сонливость."
    run = ingest_files(
        session, "TEST-T", [IncomingFile("запись.txt", text.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    original = {
        "label": "сонливость", "term_candidate": "сонливость", "term_position": text.index("сонливость"),
        "fact_type": "symptom", "author": "clinician", "precision": "unknown", "start": 0, "end": len(text),
        "source_method": "model", "review_reason": "meaning", "subject": "patient",
    }
    monkeypatch.setattr("app.extraction.pipeline.extract", lambda *_: [])
    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_: ([original], 0))
    extract_patient(session, patient, use_model=True)
    (prior,) = load_facts(session, patient.id)
    if decision:
        prior = review_fact(session, prior.id, Review(status=decision, reviewer="Врач", verified_context=True))
    monkeypatch.setattr("app.extraction.pipeline.extract", extract)
    extract_patient(session, patient)
    (current,) = load_facts(session, patient.id)
    assert current.logical_key == prior.logical_key
    assert current.confirmation_status == (decision or "unconfirmed")
    if decision:
        assert current.id == prior.id
    else:
        assert current.code == "sleepiness" and current.value["review_reason"] == "meaning"


def test_missing_term_only_after_full_repeat(session, content, monkeypatch):
    source = "Слышится шелест в ушах."
    run = ingest_files(
        session, "TEST-R", [IncomingFile("запись.txt", source.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    item = {
        "label": "шелест в ушах", "term_candidate": "шелест в ушах", "term_position": source.index("шелест"),
        "fact_type": "symptom", "author": "patient", "precision": "unknown", "start": 0, "end": len(source),
        "source_method": "model", "review_reason": "meaning", "subject": "patient",
    }
    results = [item]
    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_: (results, 0))

    def run_again(**options):
        extract_patient(session, patient, **options)
        (fact,) = load_facts(session, patient.id)
        assert fact.sources[0].quote == source
        return fact

    first = run_again(use_model=True)
    results.clear()
    assert run_again().id == first.id
    assert run_again(use_model=True, model_documents=set()).id == first.id
    missing = run_again(use_model=True)
    assert missing.version == first.version + 1 and missing.value["quality_issue"] == "not_repeated"
    assert run_again().id == run_again(use_model=True).id == missing.id
    results.append(item)
    returned = run_again(use_model=True)
    assert returned.version == missing.version + 1 and "quality_issue" not in returned.value
    results.clear()
    missing = run_again(use_model=True)
    confirmed = review_fact(session, missing.id, Review(status="confirmed", reviewer="Врач", verified_context=True))
    assert "quality_issue" not in confirmed.value and run_again(use_model=True).id == confirmed.id


@pytest.fixture
def shared_fact(session, content, monkeypatch):
    files = [
        IncomingFile(f"консультация 2025-03-10 {letter}.txt", f"Синтетическое событие {letter}.".encode())
        for letter in "AB"
    ]
    run = ingest_files(session, "SYN-S", files, data_class="synthetic", content=content)
    patient = session.get(Patient, run.patient_id)
    calls = []

    def proposals(doc, gateway, candidates):
        assert not candidates
        calls.append(doc.id)
        return [
            {
                "fact_type": "event",
                "label": "Событие",
                "date": "2025-03-10",
                "precision": "day",
                "author": "clinician",
                "source_method": "model",
                "start": 0,
                "end": len(doc.text),
            }
        ], 0

    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", proposals)
    extract_patient(session, patient, use_model=True)
    (fact,) = load_facts(session, patient.id)
    assert len(fact.sources) == 2
    a, b = session.scalars(select(SourceFile).order_by(SourceFile.file_name))
    yield fact, a, b
    assert len(calls) == 2


@pytest.mark.parametrize("removed", ["A", "B"])
def test_restore_shared_model_evidence_then_delete(session, shared_fact, removed):
    fact, a, b = shared_fact
    review_fact(session, fact.id, Review(status="confirmed", reviewer="Первый"))
    retract_file(session, a.id, "Проверка", "А")
    (single,) = load_facts(session, fact.patient_id)
    assert [s.quote for s in single.sources] == ["Синтетическое событие B."]
    review_fact(session, single.id, Review(status="rejected", reviewer="Второй"))
    session.commit()
    session.expire_all()
    restore_file(session, a.id, "А")
    (restored,) = load_facts(session, fact.patient_id)
    assert {s.quote for s in restored.sources} == {"Синтетическое событие A.", "Синтетическое событие B."}
    assert (restored.confirmation_status, restored.value["reviewer"]) == ("rejected", "Второй")

    deleted, kept = (a, "B") if removed == "A" else (b, "A")
    delete_file(session, deleted.id, "Ошибка", deleted.file_name, "А")
    (current,) = load_facts(session, fact.patient_id)
    assert [s["quote"] for s in as_dict(current)["sources"]] == [f"Синтетическое событие {kept}."]
    assert (current.confirmation_status, current.value["reviewer"]) == ("rejected", "Второй")
    session.commit()
    session.expire_all()
    assert not session.scalar(select(Fact.id).where(~Fact.sources.any()))
    assert set(session.scalars(select(FactSource.quote))) == {f"Синтетическое событие {kept}."}


def test_restore_does_not_revive_retired_proposals(session, shared_fact, monkeypatch):
    fact, a, _ = shared_fact
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_: ([], 0))
    extract_patient(session, session.get(Patient, fact.patient_id), use_model=True)
    assert not load_facts(session, fact.patient_id)
    retract_file(session, a.id, "Проверка", "А")
    restore_file(session, a.id, "А")
    assert not load_facts(session, fact.patient_id)


def test_restore_recalculates_bmi_with_latest_measurement_decision(session, content):
    files = [
        IncomingFile(f"консультация 2025-03-10 {letter}.txt", f"{letter}. Рост 160 см. Вес 80 кг.".encode())
        for letter in "AB"
    ]
    run = ingest_files(session, "SYN-M", files, data_class="synthetic", content=content)
    extract_patient(session, session.get(Patient, run.patient_id))
    a, b = session.scalars(select(SourceFile).order_by(SourceFile.file_name))
    original = load_facts(session, run.patient_id)
    bmi = next(f for f in original if f.value.get("derived"))
    assert len(bmi.sources) == 4
    retract_file(session, a.id, "Проверка", "А")
    height = next(f for f in load_facts(session, run.patient_id) if f.value.get("amount") == 160)
    review_fact(session, height.id, Review(status="rejected", reviewer="Врач"))
    refresh(session, run.patient_id)
    assert not any(f.value.get("derived") for f in load_facts(session, run.patient_id))
    restore_file(session, a.id, "А")
    assert not any(f.value.get("derived") for f in load_facts(session, run.patient_id))
    delete_file(session, b.id, "Ошибка", b.file_name, "А")
    assert not any(f.value.get("derived") for f in load_facts(session, run.patient_id))
    delete_file(session, a.id, "Ошибка", a.file_name, "А")
    assert not session.scalar(select(Fact.id))
    assert not session.scalar(select(FactSource.id))
