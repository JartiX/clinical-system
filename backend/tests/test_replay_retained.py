"""Повтор полного и частичного разбора на синтетической карте."""

import uuid

import pytest
from sqlalchemy import select

from app.assistant.hints import collect, decide, pending, pending_count
from app.assistant.plans import Changed
from app.config import settings
from app.extraction import pipeline
from app.extraction.rules import extract
from app.facts.repository import load_facts, review_fact
from app.facts.schema import Review
from app.ingest.pipeline import IncomingFile, ingest_files
from app.model_gateway import GatewayError
from app.models import AssistantHint, Document, Patient


@pytest.fixture
def chart(session, content, monkeypatch):
    session.info["actor"] = "Врач"
    text = "Тревога. Шелест листьев. Тихий звон. Звонкий шорох. Колебания цвета."
    run = ingest_files(
        session, "ReplayDemo", [IncomingFile("консультация.txt", text.encode())],
        data_class="synthetic", content=content,
    )
    patient = session.get(Patient, run.patient_id)
    doc = session.scalar(select(Document))
    monkeypatch.setattr(pipeline, "route_for", lambda _: object())
    monkeypatch.setattr(settings, "model_review", True)

    def replay(items=(), *, note=None, state="complete"):
        def fake(doc, gateway, candidates, *, discovery):
            if state == "failure":
                raise GatewayError("blocked")
            gateway.calls.append({"masked": state == "masked"})
            if state != "skipped":
                gateway.calls.append({"meaning_review": True, "review_incomplete": state == "incomplete"})
            if note:
                candidates[0].update(subject="patient", review_reason="meaning", **note)
            return [item.copy() for item in items], 0

        monkeypatch.setattr(pipeline, "model_candidates", fake)
        pipeline.extract_patient(session, patient, use_model=state != "local")
        return load_facts(session, patient.id)

    def item(label, **fields):
        start = doc.text.index(label)
        return {
            "start": start, "end": start + len(label), "term_position": start, "label": label,
            "term_candidate": label, "fact_type": "symptom", "source_method": "model",
            "precision": "unknown", "author": "clinician", "subject": "patient",
            "negated": False, "uncertain": False, "review_reason": "meaning", **fields,
        }

    return patient, doc, replay, item


@pytest.mark.parametrize("advice", [{"model_suggestion": {"negated": True}}, {"review_advice": "example"}])
def test_stale_action_is_historical_only(chart, session, advice):
    patient, _, replay, _ = chart
    (first,) = replay(note={"quality_issue": "meaning", **advice})
    for mode in ("local", "incomplete", "skipped", "masked", "failure"):
        (same,) = replay(state=mode)
        assert same.id == first.id
    (missing,) = replay()
    assert missing.supersedes_id == first.id and missing.value["quality_issue"] == "not_repeated"
    assert not (advice.keys() & missing.value.keys())
    assert replay()[0].id == replay(state="local")[0].id == missing.id
    assert advice.items() <= load_facts(session, patient.id, key=missing.logical_key)[1].value.items()
    (restored,) = replay(note={"quality_issue": "meaning", **advice})
    assert restored.value["quality_issue"] == "meaning" and advice.items() <= restored.value.items()


def test_no_reply_does_not_remove_manual_reviews_or_reopen_confirmed(chart, session):
    patient, doc, replay, item = chart
    labels = ["Шелест листьев", "Тихий звон", "Звонкий шорох", "Колебания цвета"]
    proposals = [item(name, model_suggestion={"uncertain": True}) for name in labels]
    collect(session, doc, proposals, {}, focused=True)
    session.flush()
    for hint in pending(session, patient)["hints"]:
        decide(session, patient, uuid.UUID(hint["id"]), "add", hint["revision"])
    added = [f for f in load_facts(session, patient.id) if f.value.get("requested_review")]
    assert len(added) == 4
    checked = review_fact(session, added[0].id, Review(status="confirmed", reviewer="Врач", verified_context=True))
    session.flush()
    for mode in ("complete", "local", "complete"):
        rows = [f for f in replay(state=mode) if f.value.get("requested_review")]
        assert {f.logical_key for f in rows} == {f.logical_key for f in added}
        assert [f.id for f in rows if f.confirmation_status == "confirmed"] == [checked.id]
        assert all("model_suggestion" not in f.value for f in rows)
        assert all(f.value["quality_issue"] == "not_repeated" for f in rows if f.id != checked.id)
    rows = [f for f in replay(proposals) if f.value.get("requested_review")]
    assert len(rows) == 4 and checked.id in {f.id for f in rows}
    assert all(f.value.get("quality_issue") != "not_repeated" for f in rows)


def test_focused_hint_requires_explicit_review_after_disappearance(chart, session):
    patient, doc, replay, item = chart
    proposal = item("Шелест листьев", model_suggestion={"author": "patient"})
    collect(session, doc, [proposal], {}, focused=True)
    session.flush()
    (before,) = pending(session, patient)["hints"]
    key = uuid.UUID(before["id"])
    for mode in ("local", "incomplete", "masked", "failure"):
        replay(state=mode)
        assert pending(session, patient)["hints"] == [before]
    replay()
    (old,) = pending(session, patient)["hints"]
    assert old["not_repeated"] and old["id"] == before["id"] and old["revision"] != before["revision"]
    assert "model_suggestion" not in old["proposal"]
    with pytest.raises(Changed):
        decide(session, patient, key, "add", old["revision"])
    with pytest.raises(Changed):
        decide(session, patient, key, "add", before["revision"], confirmed_advice=True)
    collect(session, doc, [proposal], {}, focused=True)
    session.flush()
    assert pending(session, patient)["hints"] == [before]
    replay()
    assert pending_count(session, patient) == 1
    decide(session, patient, key, "add", old["revision"], confirmed_advice=True)
    assert pending_count(session, patient) == 0
    (added,) = [f for f in load_facts(session, patient.id) if f.value.get("requested_review")]
    assert added.value["quality_issue"] == "not_repeated" and not added.value.get("model_suggestion")
    assert session.scalar(select(AssistantHint)).reviewer == "Врач"


def test_stale_dictionary_hint_keeps_its_identity_and_never_becomes_a_fact(chart, session):
    patient, doc, replay, item = chart
    proposal = item("Тихий звон", term_only=True)
    collect(session, doc, [proposal], {}, focused=True)
    session.flush()
    (before,) = pending(session, patient)["hints"]
    replay()
    (old,) = pending(session, patient)["hints"]
    assert old["kind"] == "term" and old["not_repeated"] and old["action"] is None
    assert old["revision"] != before["revision"]
    with pytest.raises(Changed):
        decide(session, patient, uuid.UUID(old["id"]), "add", old["revision"], confirmed_advice=True)
    collect(session, doc, [proposal], {}, focused=True)
    session.flush()
    assert pending(session, patient)["hints"] == [before]
    assert len(load_facts(session, patient.id)) == 1


@pytest.mark.parametrize("decision", [None, "confirmed", "rejected"])
def test_added_term_keeps_review_chain_when_dictionary_recognizes_it(session, content, monkeypatch, decision):
    session.info["actor"] = "Врач"
    text = "Появилась сонливость."
    monkeypatch.setattr(pipeline, "extract", lambda *_: [])
    run = ingest_files(
        session, "ReplayTerm", [IncomingFile("консультация.txt", text.encode())],
        data_class="synthetic", content=content,
    )
    patient = session.get(Patient, run.patient_id)
    doc = session.scalar(select(Document))
    item = {
        "label": "сонливость", "term_candidate": "сонливость", "term_position": text.index("сонливость"),
        "fact_type": "symptom", "author": "clinician", "precision": "unknown", "start": 0, "end": len(text),
        "source_method": "model", "review_reason": "meaning", "subject": "patient",
    }
    with monkeypatch.context() as before:
        before.setattr("app.assistant.term_hints.queue_state", lambda *_: ([], set()))
        before.setattr("app.assistant.hints.terms", list)
        before.setattr("app.extraction.catalog.terms", list)
        collect(session, doc, [item], {}, focused=True)
        session.flush()
        (hint,) = pending(session, patient)["hints"]
        decide(session, patient, uuid.UUID(hint["id"]), hint["action"], hint["revision"])
        (old,) = load_facts(session, patient.id)
        if decision:
            old = review_fact(session, old.id, Review(status=decision, reviewer="Врач", verified_context=True))
        assert old.code is None
    session.flush()
    monkeypatch.setattr(pipeline, "extract", extract)
    pipeline.extract_patient(session, patient)
    (current,) = load_facts(session, patient.id)
    assert current.logical_key == old.logical_key and current.value["requested_review"]
    assert current.confirmation_status == (decision or "unconfirmed")
    assert current.sources[0].quote == text
    if decision:
        assert current.id == old.id and current.code is None
    else:
        assert current.code == "sleepiness"
    assert not pending_count(session, patient)
