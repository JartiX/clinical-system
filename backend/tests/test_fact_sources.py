"""Цитаты из нескольких файлов и история решений на синтетических данных."""

import pytest
from sqlalchemy import select

from app.extraction.pipeline import extract_patient, refresh
from app.facts.repository import as_dict, load_facts, review_fact
from app.facts.schema import Review
from app.files import delete_file, restore_file, retract_file
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Fact, FactSource, Patient, SourceFile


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
