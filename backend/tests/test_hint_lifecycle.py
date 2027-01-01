"""Подсказки живут вместе с источником и зависят лишь от относящихся к ним понятий."""

import uuid

from sqlalchemy import select

from app.assistant.fragments import FragmentPlan
from app.assistant.plans import digest
from app.extraction.catalog import active_catalog, base_terms, relevant_revision
from app.extraction.windows import Window
from app.models import (
    AssistantHint,
    Document,
    Fact,
    TerminologyBaseEdit,
    TerminologyProposal,
)

from . import test_assistant_workflows as flow
from .test_facts_api import BASE, upload, work

client = flow.client
model = flow.model
HINTS = flow.HINTS


def _pending(client):
    (hint,) = client.get(HINTS).raise_for_status().json()["hints"]
    return hint


def test_unrelated_change_keeps_preview_and_no_duplicate_on_rerun(client, engine, session, model):
    term = "шум в голове"
    quote = "Ощущаю шум в голове"
    upload(client, quote)
    work(engine)
    model.response["extractions"] = [flow._symptom(quote, term, new_term=term)]
    url, body, _ = flow._plan(client, quote, term)
    unrelated = next(t for t in base_terms() if t.code == "N06AB06")
    session.add(TerminologyBaseEdit(
        id=unrelated.base_id, label="Тестовое название", version=2, updated_by="expert", reason="Тест",
    ))
    session.commit()
    result = client.post(url, json=body).raise_for_status().json()
    assert result["count"] == 1
    before = _pending(client)
    assert before["action"] == "add"
    entry = TerminologyProposal(
        id=uuid.uuid4(), fact_type="symptom", label=term, code="local:noise",
        status="approved", created_by="expert",
    )
    session.add(entry)
    session.commit()
    current = _pending(client)
    assert current["catalog_state"] == "recognized" and current["proposal"]["code"] == entry.code
    path = HINTS + "/" + current["id"]
    assert client.post(path, json={"decision": "add", "revision": before["revision"]}).status_code == 409
    client.post(path, json={"decision": current["action"], "revision": current["revision"]}).raise_for_status()
    (item,) = client.get(BASE + "/facts").json()["facts"]
    assert item["status"] == "unconfirmed" and item["code"] == entry.code
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    (repeated,) = client.get(BASE + "/facts").json()["facts"]
    assert repeated["label"] == term and repeated["code"] == entry.code


def test_old_context_rechecked_without_publishing_or_changing_source(client, engine, session):
    preceding = "Заметны отёки кистей и лица."
    quote = "Жалобы на дрожание век"
    term = "дрожание век"
    source = preceding + " " + quote
    upload(client, source)
    work(engine)
    doc = session.scalar(select(Document))
    doc.doc_type = "psychiatric_exam"
    proposal = {
        "label": term, "term_candidate": term, "term_position": source.index(term), "fact_type": "symptom",
        "subject": "unclear", "author": "patient", "source_method": "model", "review_reason": "subject",
        "start": source.index(quote), "end": len(source), "precision": "unknown", "uncertain": False,
        "_subject_evidence": {"start": 0, "end": len(preceding)}, "_catalog": "older",
    }
    session.add(AssistantHint(
        document_id=doc.id, proposal=proposal, digest=digest("context", None, proposal), kind="context",
    ))
    session.commit()
    hint = _pending(client)
    assert hint["kind"] == "proposal" and hint["can_add"] and not hint["catalog_changed"]
    assert hint["proposal"]["subject"] == "patient" and hint["quote"] == quote
    assert session.scalar(select(AssistantHint)).proposal["subject"] == "unclear"
    assert not session.scalar(select(Fact))
    path = HINTS + "/" + hint["id"]
    client.post(path, json={"decision": "add", "revision": hint["revision"]}).raise_for_status()
    (fact,) = client.get(BASE + "/facts").json()["facts"]
    assert fact["status"] == "unconfirmed" and fact["sources"][0]["quote"] == quote


def test_dictionary_revision_tracks_only_matching_phrases(session):
    text = "Врач отметил новый шум"
    with active_catalog(session):
        before = relevant_revision(text)
    entry = TerminologyProposal(
        id=uuid.uuid4(), fact_type="symptom", code="local:noise", label="Иной шум",
        status="approved", created_by="expert",
    )
    session.add(entry)
    session.flush()
    with active_catalog(session):
        assert before == relevant_revision(text)
    entry.label = "Новый шум"
    session.flush()
    with active_catalog(session):
        assert before != relevant_revision(text)


def test_part_of_a_denied_term_can_be_selected():
    plan = FragmentPlan(None, Window(0, 0, 21), 7, 12, "one", "two")
    assert plan.includes({"start": 0, "end": 21, "term_position": 7, "term_literal": "живот не болит"})
    assert not plan.includes({"start": 0, "end": 21, "term_position": 7})
