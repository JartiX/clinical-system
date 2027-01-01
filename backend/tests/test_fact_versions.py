"""Подсказки к проверке и неизменность прошлых версий на синтетической карте."""

from collections import Counter

import pytest

from app.facts.repetitions import _legacy_confirmations
from app.facts.repository import load_facts, reconcile, review_fact, source_key
from app.facts.schema import Review
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import IngestionRun, Patient


@pytest.fixture
def extracted(session, content):
    source = IncomingFile("осмотр.txt", "Беспокоит тревога.".encode())
    run = ingest_files(session, "AdviceDemo", [source], data_class="synthetic", content=content)
    patient = session.get(Patient, run.patient_id)
    (fact,) = load_facts(session, patient.id)
    return patient, run, fact


def _rerun(session, patient, run, fact, **updates):
    key = fact.logical_key
    sources = {source_key(source): source for source in fact.sources}
    value = {**fact.value, **updates}
    if updates.get("review_advice") is None:
        value.pop("review_advice", None)
    reconcile(
        session,
        patient,
        run,
        [fact.sources[0].fragment.document],
        {key: fact},
        {key: value},
        {key: sources},
        set(),
        Counter(),
        set(),
        keep_failed=set(),
        restored={},
    )
    session.flush()
    (current,) = load_facts(session, patient.id)
    return current


def test_advice_changes_version_without_changing_fact_identity(session, extracted):
    patient, run, initial = extracted
    current = initial
    for code in ("question", "condition", "heading", "example", "normal", "unrelated", "unsupported", None):
        changed = _rerun(session, patient, run, current, review_advice=code)
        assert changed.logical_key == initial.logical_key and changed.supersedes_id == current.id
        assert changed.version == current.version + 1 and not current.is_current
        assert changed.value.get("review_advice") == code
        assert _rerun(session, patient, run, changed, review_advice=code).id == changed.id
        current = changed
    assert "review_advice" not in current.value
    assert len(load_facts(session, patient.id, key=initial.logical_key)) == 9


@pytest.mark.parametrize("status", ["confirmed", "corrected", "rejected"])
def test_review_drops_advice_and_suggestion_only_in_new_version(session, extracted, status):
    patient, run, initial = extracted
    candidate = _rerun(
        session,
        patient,
        run,
        initial,
        review_advice="question",
        model_suggestion={"uncertain": True},
    )
    decision = Review(
        status=status,
        reviewer="Врач",
        verified_context=True,
        changes={"uncertain": True} if status == "corrected" else {},
    )
    saved = review_fact(session, candidate.id, decision)
    assert saved.confirmation_status == status and saved.supersedes_id == candidate.id
    assert not ({"review_advice", "model_suggestion"} & saved.value.keys())
    assert candidate.value["review_advice"] == "question" and candidate.value["model_suggestion"]
    assert _rerun(session, patient, run, saved, review_advice="normal").id == saved.id
    assert "review_advice" not in saved.value
    if status == "confirmed":
        # Эмулируем старую запись до появления явной ссылки на исходное решение.
        review = session.get(IngestionRun, saved.ingestion_run_id)
        review.report = {k: v for k, v in review.report.items() if k != "comparison_origin"}
        session.flush()
        assert _legacy_confirmations(session, patient.id)[str(saved.id)][0] == str(candidate.id)
