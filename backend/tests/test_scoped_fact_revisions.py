"""Проверка принадлежности и независимых решений при повторах одного понятия."""

import pytest

from app.extraction import pipeline
from app.facts.repository import load_facts, review_fact
from app.facts.schema import Review
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Patient


def _patient(db, content, text):
    source = IncomingFile("консультация 2025-03-10.txt", text.encode())
    run = ingest_files(
        db, "ContextDemo", [source], data_class="synthetic", content=content
    )
    return db.get(Patient, run.patient_id)


def _snapshot(db, patient):
    return {
        f.logical_key: (
            f.id,
            f.version,
            f.confirmation_status,
            f.value.copy(),
            sorted((s.quote_start, s.quote_end) for s in f.sources),
        )
        for f in load_facts(db, patient.id)
    }


def _with_notes(monkeypatch, changes):
    extract = pipeline.extract

    def run(*args, **kwargs):
        results = extract(*args, **kwargs)
        for item, attrs in zip(results, changes, strict=True):
            if attrs:
                item.update(review_reason="meaning", subject="patient")
                item.update(attrs)
        return results

    monkeypatch.setattr(pipeline, "extract", run)
    return extract


@pytest.mark.parametrize("first", ["", "Тревога. "])
def test_local_review_preserves_previous_subject_before_binding_key(
    session, content, monkeypatch, first
):
    text = (
        first
        + "Сестре рассказывает, что испытывает тревогу, когда появляется в местах скопления людей."
    )
    notes = ([{}] if first else []) + [
        {"model_subject": "patient", "quality_issue": "author"}
    ]
    original = _with_notes(monkeypatch, notes)
    patient = _patient(session, content, text)
    before = _snapshot(session, patient)
    assert len(before) == 1
    assert next(iter(before.values()))[3]["subject"] == "patient"
    monkeypatch.setattr(pipeline, "extract", original)
    for _ in range(2):
        report = pipeline.extract_patient(session, patient)
        assert _snapshot(session, patient) == before
        assert report["created"] == report["retired"] == report["updated"] == 0


TEXT = "Тревога. Вечером тревога. Ночью тревога. По утрам тревога."


def test_local_group_warning_cannot_hide_unresolved_subject():
    from app.facts.reconciliation import _review_value

    previous = {"review_reason": "subject", "subject": "unclear", "quality_issue": "subject"}
    local = {**previous, "quality_issue": "incomplete"}
    assert _review_value(previous, local, missing=False, complete=False) == previous
    assert _review_value(previous, local, missing=True, complete=False) == previous
    assert _review_value(previous, local, missing=False, complete=True) == local


def test_distinct_statements_about_symptom_evolution_keep_separate_sources(session, content):
    text = "При поступлении отмечает тревогу. После беседы тревога прошла."
    patient = _patient(session, content, text)
    before = _snapshot(session, patient)
    assert len(before) == 2 and all(len(row[-1]) == 1 for row in before.values())
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before


def test_new_header_evidence_revises_the_same_unconfirmed_fact(session, content, monkeypatch):
    original = pipeline.extract

    def without_header(*args, **kwargs):
        (item,) = original(*args, **kwargs)
        item.pop("evidence")
        item.update(intent="mention", action="mention", model_suggestion={"action": "prescribed"},
                    quality_issue="action", review_reason="meaning")
        return [item]

    monkeypatch.setattr(pipeline, "extract", without_header)
    patient = _patient(session, content, "Рекомендации:\nСертралин 50 мг утром.")
    (before,) = load_facts(session, patient.id)
    monkeypatch.setattr(pipeline, "extract", original)
    monkeypatch.setattr(pipeline, "route_for", lambda _: object())
    monkeypatch.setattr(pipeline, "model_candidates", lambda *_, discovery: ([], 0))
    pipeline.extract_patient(session, patient, use_model=True)
    (current,) = load_facts(session, patient.id)
    assert current.logical_key == before.logical_key
    assert current.value.get("quality_issue") != "not_repeated"
    assert current.value["action"] == "prescribed" and len(current.sources) == 2
    saved = _snapshot(session, patient)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == saved


@pytest.mark.parametrize(
    "attrs",
    [
        {"review_advice": "example"},
        {"model_suggestion": {"author": "patient"}},
        {"model_suggestion": {"negated": True}},
    ],
)
def test_different_sources_preserve_only_their_own_review(
    session, content, monkeypatch, attrs
):
    other = {"model_suggestion": {"uncertain": True}}
    original = _with_notes(monkeypatch, [{}, attrs, other, attrs])
    patient = _patient(session, content, TEXT)
    before = _snapshot(session, patient)
    assert len(before) == 3
    groups = {tuple(start for start, _ in row[-1]): row[3] for row in before.values()}
    assert not groups[(0,)].get("review_advice") and not groups[(0,)].get(
        "model_suggestion"
    )
    assert (
        groups[(TEXT.index("Ночью"),)]["model_suggestion"] == other["model_suggestion"]
    )
    paired = groups[(TEXT.index("Вечером"), TEXT.index("По утрам"))]
    assert all(paired[k] == value for k, value in attrs.items())
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before
    monkeypatch.setattr(pipeline, "extract", original)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before


def test_fresh_scope_splits_previous_common_advice_without_rewriting_history(
    session, content, monkeypatch
):
    advice = {"review_advice": "example"}
    notes = [advice] * 4
    original = _with_notes(monkeypatch, notes)
    patient = _patient(session, content, TEXT)
    (prior,) = load_facts(session, patient.id)
    assert len(prior.sources) == 4 and prior.value["review_advice"] == "example"
    notes[:] = [{}, advice, {}, advice]
    pipeline.extract_patient(session, patient)
    current = load_facts(session, patient.id)
    assert len(current) == 2
    assert not prior.is_current and len(prior.sources) == 4
    for row in current:
        expected = (
            ["Вечером", "По утрам"]
            if row.value.get("review_advice")
            else ["Тревога", "Ночью"]
        )
        assert sorted(s.quote_start for s in row.sources) == [
            TEXT.index(word) for word in expected
        ]
    snapshot = _snapshot(session, patient)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == snapshot
    monkeypatch.setattr(pipeline, "extract", original)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == snapshot


def test_author_and_polarity_are_distinct_but_equivalent_notes_share_sources(
    session, content, monkeypatch
):
    correction = {"model_suggestion": {"author": "patient", "uncertain": True}}
    _with_notes(
        monkeypatch,
        [
            correction,
            {"model_suggestion": {"uncertain": True, "author": "patient"}},
            {"author": "patient"},
            {"negated": True},
        ],
    )
    patient = _patient(session, content, TEXT)
    current = load_facts(session, patient.id)
    assert sorted(len(f.sources) for f in current) == [1, 1, 2]
    assert sum(f.value["author"] == "patient" for f in current) == 1
    assert sum(f.negated for f in current) == 1
    before = _snapshot(session, patient)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before


@pytest.mark.parametrize("status", ["confirmed", "corrected", "rejected"])
def test_different_proposals_never_split_an_existing_manual_decision(
    session, content, monkeypatch, status
):
    patient = _patient(session, content, TEXT)
    (initial,) = load_facts(session, patient.id)
    decision = Review(
        reviewer="Врач",
        status=status,
        changes={"author": "patient"} if status == "corrected" else {},
    )
    review_fact(session, initial.id, decision)
    before = _snapshot(session, patient)
    _with_notes(
        monkeypatch,
        [
            {},
            {"review_advice": "question"},
            {"model_suggestion": {"negated": True}},
            {},
        ],
    )
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before


def test_split_of_previous_alternative_keeps_each_source_once(
    session, content, monkeypatch
):
    advice = {"review_advice": "example"}
    notes = [{}, advice, advice, {}]
    original = _with_notes(monkeypatch, notes)
    patient = _patient(session, content, TEXT)
    notes[2] = {"model_suggestion": {"author": "patient"}}
    pipeline.extract_patient(session, patient)
    current = load_facts(session, patient.id)
    assert sorted(len(f.sources) for f in current) == [1, 1, 2]
    before = _snapshot(session, patient)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before
    monkeypatch.setattr(pipeline, "extract", original)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before


@pytest.mark.parametrize("index", [0, 1, 2])
def test_one_changed_advice_out_of_three_is_stable(
    session, content, monkeypatch, index
):
    phrases = ["Тревога", "Вечером тревога", "Ночью тревога"]
    text = ". ".join(phrases) + "."
    notes = [{"model_suggestion": {"author": "patient"}} for _ in phrases]
    original = _with_notes(monkeypatch, notes)
    patient = _patient(session, content, text)
    (prior,) = load_facts(session, patient.id)
    assert len(prior.sources) == 3
    notes[index] = {"review_advice": "example"}
    pipeline.extract_patient(session, patient)
    current = load_facts(session, patient.id)
    assert len(current) == 2
    (advice,) = [row for row in current if row.value.get("review_advice")]
    (change,) = [row for row in current if row.value.get("model_suggestion")]
    assert change.logical_key == prior.logical_key and change.supersedes_id == prior.id
    assert [s.quote for s in advice.sources] == [phrases[index]]
    assert {s.quote for s in change.sources} == set(phrases) - {phrases[index]}
    assert len(prior.sources) == 3 and not prior.is_current
    snapshot = _snapshot(session, patient)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == snapshot
    monkeypatch.setattr(pipeline, "extract", original)
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == snapshot


@pytest.mark.parametrize("ending", [".", ".."])
def test_local_repeat_keeps_the_complete_model_quote_and_frequency(
    session, content, monkeypatch, ending
):
    text = "Тревога. Вечером возникает тревога" + ending
    suggestion = {"frequency": "вечером", "author": "patient"}
    original = _with_notes(
        monkeypatch,
        [
            {},
            {
                "model_suggestion": suggestion,
                "quality_issue": "author",
                "evidence": [{"start": text.index("Вечером"), "end": len(text)}],
            },
        ],
    )
    patient = _patient(session, content, text)
    before = _snapshot(session, patient)
    assert len(before) == 2
    (proposal,) = [row for row in before.values() if row[3].get("model_suggestion")]
    assert proposal[3]["model_suggestion"] == suggestion and proposal[4] == [
        (text.index("Вечером"), len(text))
    ]
    monkeypatch.setattr(pipeline, "extract", original)
    for _ in range(2):
        pipeline.extract_patient(session, patient)
        assert _snapshot(session, patient) == before


@pytest.mark.parametrize("issue", ["meaning", "incomplete", "author"])
def test_separated_event_keeps_specific_warning_on_local_repeat(
    session, content, monkeypatch, issue
):
    text = "Госпитализация состоялась. Госпитализация завершилась."
    notes = [{}, {"quality_issue": issue}]
    _with_notes(monkeypatch, notes)
    patient = _patient(session, content, text)
    before = _snapshot(session, patient)
    assert len(before) == 2
    assert (
        next(row for row in before.values() if row[3].get("event_position"))[3][
            "quality_issue"
        ]
        == issue
    )
    notes[1] = {}
    pipeline.extract_patient(session, patient)
    assert _snapshot(session, patient) == before
    notes[1] = {"quality_issue": "denial", "model_suggestion": {"negated": True}}
    pipeline.extract_patient(session, patient)
    current = _snapshot(session, patient)
    assert (
        next(row for row in current.values() if row[3].get("event_position"))[3][
            "quality_issue"
        ]
        == "denial"
    )
