"""Повтор разбора и возврат источника в одной цепочке версий."""

from itertools import pairwise

import pytest
from sqlalchemy import select

from app.extraction import pipeline
from app.facts.repository import load_facts, review_fact
from app.facts.schema import Review
from app.files import restore_file, retract_file
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Patient, SourceFile


@pytest.mark.parametrize("decision", ["confirmed", "rejected", None])
def test_withdrawal_restores_decision_and_review_history(session, content, monkeypatch, decision):
    source = IncomingFile("консультация 2025-03-10.txt", "Тревога.".encode())
    run = ingest_files(session, "ReplayHistory", [source], data_class="synthetic", content=content)
    patient = session.get(Patient, run.patient_id)
    source_id = session.scalar(select(SourceFile.id))
    (first,) = load_facts(session, patient.id)
    if decision:
        first = review_fact(session, first.id, Review(status=decision, reviewer="Врач"))
        session.flush()

    # При исчезновении кандидата из полного разбора решение врача приоритетно.
    monkeypatch.setattr(pipeline, "route_for", lambda _: object())
    monkeypatch.setattr(pipeline, "model_candidates", lambda *_, discovery: ([], 0))
    monkeypatch.setattr(pipeline, "extract", lambda *_: [])
    pipeline.extract_patient(session, patient, use_model=True)
    (before,) = load_facts(session, patient.id)
    if decision:
        assert before.id == first.id
    else:
        assert before.supersedes_id == first.id and before.value["quality_issue"] == "not_repeated"

    retract_file(session, source_id, "Проверка отзыва", "Врач")
    assert not load_facts(session, patient.id)
    restore_file(session, source_id, "Врач")
    (current,) = load_facts(session, patient.id)
    assert current.logical_key == before.logical_key
    assert current.confirmation_status == (decision or "unconfirmed")
    assert current.sources[0].quote == before.sources[0].quote
    assert current.value.get("quality_issue") == before.value.get("quality_issue")
    history = load_facts(session, patient.id, key=before.logical_key)
    assert history[0].id == current.id and sum(f.is_current for f in history) == 1
    assert all(new.supersedes_id == old.id for new, old in pairwise(history))
    assert pipeline.extract_patient(session, patient)["unchanged"] == 1
