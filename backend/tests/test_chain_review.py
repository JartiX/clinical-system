"""Решения по связям и точные позиции цитат на синтетической карте."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.assistant.chain_review import annotate, current_links, decide
from app.assistant.plans import Changed
from app.facts.repository import review_fact, text_documents
from app.facts.schema import Review
from app.files import restore_file, retract_file
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Fact, FactSource, IngestionRun, Patient


@pytest.fixture
def card(session, content):
    files = [
        IncomingFile(f"беседа 2025-01-0{day}.txt", f"Первый отрывок {day}. Второй отрывок.".encode())
        for day in range(1, 5)
    ]
    run = ingest_files(session, "TEST-CONTEXT", files, data_class="synthetic", content=content)
    return session.get(Patient, run.patient_id), list(session.scalars(text_documents(run.patient_id)))


def _link(*docs, explanation="Два сообщения для сверки."):
    return {
        "kind": "reference",
        "explanation": explanation,
        "sources": [
            {"fragment_id": str(part.id), "start": part.start_offset, "end": part.start_offset + part.text.index(".") + 1}
            for doc in docs
            for part in doc.fragments[:1]
        ],
    }


def _save(session, patient, docs, *links, incomplete=False):
    annotate(session, patient, links)
    now = datetime.now(UTC)
    report = {
        "links": list(links), "document_ids": [str(doc.id) for doc in docs],
        "status": "partial" if incomplete else "ready" if links else "empty",
        "coverage": {"eligible": len(docs), "processed": len(docs) - int(incomplete)},
        "discarded": 0, "failed_batches": int(incomplete), "skipped_fragments": False,
    }
    session.add(IngestionRun(
        patient_id=patient.id, kind="context_assist", agent="врач", status="done",
        started_at=now, finished_at=now, report={"chain_result": report},
    ))


def _decide(session, patient, link, decision):
    return decide(session, patient, link["id"], link["revision"], decision, "врач")


def _fact(session, patient, doc, logical_key, *, status="unconfirmed", current=True, **extra):
    part = doc.fragments[0]
    fact = Fact(
        patient_id=patient.id, logical_key=f"extracted:{logical_key}", is_current=current,
        data_class=patient.data_class, fact_type="event", confirmation_status=status,
        epistemic_status="rule_derived", created_by="тест",
        value={
            "fact_type": "event", "source_method": "rules", "negated": False,
            "author": "patient", "label": "Наблюдение", "precision": "unknown", **extra,
        },
        sources=[FactSource(
            fragment_id=part.id, quote_start=part.start_offset, quote_end=part.end_offset, quote=part.text,
        )],
    )
    session.add(fact)
    session.flush()
    return fact


def test_current_links_merge_scopes_and_keep_decisions(session, card):
    patient, docs = card
    a, b, c, d = docs
    _save(session, patient, docs, _link(a, b), _link(c, d), _link(a, c))
    first, accepted, cross = current_links(session, patient)["links"]
    assert _decide(session, patient, accepted, "confirmed") == {"ok": True}
    _save(session, patient, [b, a], _link(b, a, explanation="Повторная сверка."))
    repeat = current_links(session, patient)
    newest, confirmed, retained = repeat["links"]
    assert repeat["coverage"] == {"eligible": 2, "processed": 2}
    assert newest["id"] == first["id"] and newest["revision"] != first["revision"]
    assert newest["explanation"] == "Повторная сверка."
    assert confirmed["id"] == accepted["id"] and confirmed["decision"] == "confirmed"
    assert retained["id"] == cross["id"]
    with pytest.raises(Changed):
        _decide(session, patient, first, "rejected")

    _save(session, patient, [a, b], incomplete=True)
    partial = current_links(session, patient)
    assert partial["status"] == "partial" and partial["failed_batches"] == 1
    assert {item["id"] for item in partial["links"]} == {newest["id"], confirmed["id"], retained["id"]}

    _save(session, patient, docs)
    (survivor,) = current_links(session, patient)["links"]
    assert survivor["id"] == accepted["id"] and survivor["decision"] == "confirmed"
    assert _decide(session, patient, survivor, None) == {"ok": True}
    assert not current_links(session, patient)["links"]
    reviews = list(session.scalars(select(IngestionRun).where(IngestionRun.kind == "context_review")))
    assert len(reviews) == 2
    assert all(set(row.report) == {"link_id", "evidence", "decision"} for row in reviews)


def test_sources_only_show_current_overlapping_facts_and_semantic_changes_need_review(session, card):
    patient, docs = card
    a, b, _, _ = docs
    position = a.fragments[0].start_offset
    inside = _fact(session, patient, a, "inside", term_position=position)
    outside = _link(a, b)["sources"][0]["end"]
    _fact(session, patient, a, "outside", measurement_position=outside)
    _fact(session, patient, a, "old", current=False)
    _fact(session, patient, a, "rejected", status="rejected")
    other = Patient(code="TEST-OTHER", data_class="synthetic")
    session.add(other)
    session.flush()
    _fact(session, other, a, "other")
    _save(session, patient, [a, b], _link(a, b))
    (initial,) = current_links(session, patient)["links"]
    assert initial["sources"][0]["fact_ids"] == [str(inside.id)]
    assert initial["sources"][1]["fact_ids"] == []
    assert _decide(session, patient, initial, "confirmed") == {"ok": True}
    with pytest.raises(Changed):
        _decide(session, patient, initial, "rejected")
    (before_fact_review,) = current_links(session, patient)["links"]

    accepted = review_fact(session, inside.id, Review(status="confirmed", reviewer="врач"))
    (confirmed,) = current_links(session, patient)["links"]
    assert confirmed["sources"][0]["fact_ids"] == [str(accepted.id)]
    assert confirmed["decision"] == "confirmed" and not confirmed["needs_review"]
    with pytest.raises(Changed):
        _decide(session, patient, before_fact_review, None)

    corrected = review_fact(
        session, accepted.id, Review(status="corrected", reviewer="врач", changes={"negated": True})
    )
    (changed,) = current_links(session, patient)["links"]
    assert changed["sources"][0]["fact_ids"] == [str(corrected.id)]
    assert changed["decision"] is None and changed["needs_review"]
    assert _decide(session, patient, changed, "rejected") == {"ok": True}
    (reviewed,) = current_links(session, patient)["links"]
    assert reviewed["decision"] == "rejected" and not reviewed["needs_review"]
    review_fact(session, corrected.id, Review(status="rejected", reviewer="врач"))
    (without_fact,) = current_links(session, patient)["links"]
    assert without_fact["sources"][0]["fact_ids"] == []
    assert without_fact["decision"] is None and without_fact["needs_review"]


def test_source_changes_preserve_unrelated_links_and_reopen_only_current_clicks(session, card, content):
    patient, docs = card
    a, b, c, d = docs
    _save(session, patient, docs, _link(a, b), _link(c, d))
    left, right = current_links(session, patient)["links"]
    assert _decide(session, patient, right, "confirmed") == {"ok": True}

    retract_file(session, a.source_file_id, "Тест отзыва", "врач")
    result = current_links(session, patient)
    assert result["status"] == "partial"
    (survivor,) = result["links"]
    assert survivor["id"] == right["id"] and survivor["decision"] == "confirmed"
    with pytest.raises(Changed):
        _decide(session, patient, left, "confirmed")

    restore_file(session, a.source_file_id, "врач")
    restored, _ = current_links(session, patient)["links"]
    assert restored["id"] == left["id"] and restored["revision"] != left["revision"]
    with pytest.raises(Changed):
        _decide(session, patient, left, "confirmed")

    ingest_files(
        session, patient.code, [IncomingFile("беседа 2025-01-01.txt", "Исправленный отрывок.".encode())],
        data_class="synthetic", content=content,
    )
    (after_new_version,) = current_links(session, patient)["links"]
    assert after_new_version["id"] == right["id"] and after_new_version["decision"] == "confirmed"
    with pytest.raises(Changed):
        _decide(session, patient, restored, "confirmed")


def test_previous_pair_report_is_visible_until_new_chain_analysis(session, card):
    patient, docs = card
    a, b, _, _ = docs
    first, second = _link(a, b)["sources"]
    session.add(IngestionRun(
        patient_id=patient.id, kind="context_assist", agent="врач", status="done",
        report={
            "context_batches": [{"pairs": [{"kind": "reference", "first": first, "second": second}]}],
            "document_ids": [str(a.id), str(b.id)], "context_status": "ready", "discarded": 0,
        },
    ))
    result = current_links(session, patient)
    assert result["status"] == "ready" and result["coverage"] is None
    (link,) = result["links"]
    assert [s["doc_id"] for s in link["sources"]] == [str(a.id), str(b.id)]
    _save(session, patient, [a, b])
    assert current_links(session, patient)["links"] == []


def test_non_overlapping_quotes_in_one_fragment_can_form_a_link(session, card):
    patient, docs = card
    doc = docs[0]
    fragment = doc.fragments[0]
    valid = _link(doc, doc)
    valid["sources"][1].update(start=fragment.start_offset + fragment.text.index("Второй"), end=fragment.end_offset)
    repeated = _link(doc, doc)
    overlapping = _link(doc, doc)
    overlapping["sources"][1].update(start=fragment.start_offset + 1, end=fragment.end_offset)
    _save(session, patient, [doc], valid, repeated, overlapping)

    (link,) = current_links(session, patient)["links"]
    first, second = link["sources"]
    assert first["fragment_id"] == second["fragment_id"]
    assert first["quote"] == "Первый отрывок 1." and second["quote"] == "Второй отрывок."
    assert _decide(session, patient, link, "confirmed") == {"ok": True}


def test_nested_proposals_do_not_hide_existing_decisions(session, card):
    patient, (a, b, c, _) = card
    _save(session, patient, [a, b], _link(a, b))
    (prior,) = current_links(session, patient)["links"]
    _decide(session, patient, prior, "confirmed")
    _save(session, patient, [a, b, c], _link(a, b), _link(b, c), _link(a, b, c))
    links = current_links(session, patient)["links"]
    assert sorted(len(item["sources"]) for item in links) == [2, 3]
    assert next(item for item in links if item["id"] == prior["id"])["decision"] == "confirmed"


def test_delete_removes_cached_text_but_preserves_unrelated_sources(session, card):
    from app.files import delete_file

    patient, docs = card
    a, b, c, d = docs
    _save(session, patient, docs, _link(a, b), _link(c, d))
    run = session.scalar(select(IngestionRun).filter_by(kind="context_assist"))
    run.report = {**run.report, "chain_cache": {"example": "Контекст удалённого документа"}}
    session.flush()
    delete_file(session, a.source_file_id, "Проверка очистки", a.source_file.file_name, "врач")
    assert "chain_cache" not in run.report
    (other,) = current_links(session, patient)["links"]
    assert not other["explanation"]
    assert {s["doc_id"] for s in other["sources"]} == {str(c.id), str(d.id)}
