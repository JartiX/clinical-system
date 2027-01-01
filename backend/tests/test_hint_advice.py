"""Решения по советам о пропуске и уже учтённым предложениям."""

import pytest
from sqlalchemy import select

from app.assistant.hints import collect
from app.facts.repository import latest_facts
from app.models import Document, Fact, Patient

from . import test_assistant_workflows as flow
from .test_facts_api import BASE, upload, work

client = flow.client


def _record(text, **attrs):
    return {
        "label": "Тревога",
        "code": "anxiety",
        "fact_type": "symptom",
        "author": "clinician",
        "source_method": "model",
        "subject": "patient",
        "negated": False,
        "uncertain": False,
        "precision": "unknown",
        "start": 0,
        "end": len(text),
        "review_reason": "meaning",
        **attrs,
    }


def _collect(session, proposal, *, full=False):
    session.expire_all()
    patient = session.scalar(select(Patient))
    doc = session.scalar(select(Document))
    batch = []
    ids = collect(
        session,
        doc,
        [proposal],
        latest_facts(session, patient),
        focused=not full,
        mergeable=batch,
    )
    session.commit()
    return ids, batch


def _decide(client, item, decision, **options):
    return client.post(
        flow.HINTS + "/" + item["id"],
        json={"decision": decision, "revision": item["revision"], **options},
    )


@pytest.mark.parametrize(
    "subject, action", [("patient", "add"), ("unclear", "patient")]
)
def test_advice_requires_explicit_override_and_can_be_restored(
    client, engine, session, subject, action
):
    quote = "Бывает ли волнение?"
    upload(client, quote)
    work(engine)
    proposal = _record(quote, review_advice="question", subject=subject)
    (key,), _ = _collect(session, proposal)
    (hint,) = client.get(flow.HINTS).json()["hints"]
    assert hint["action"] == action and hint["proposal"]["review_advice"] == "question"
    assert _decide(client, hint, action).status_code == 409
    assert _decide(client, hint, action, confirmed_advice="true").status_code == 422
    assert (
        _decide(
            client, hint, action, confirmed_advice=True, revision="a" * 64
        ).status_code
        == 409
    )
    assert (
        client.post(
            flow.HINTS + "/" + key, json={"decision": action, "confirmed_advice": True}
        ).status_code
        == 409
    )
    assert not session.scalar(select(Fact))
    _decide(client, hint, "dismiss").raise_for_status()
    assert _collect(session, proposal, full=True) == ([], [])
    assert not _collect(session, proposal)[0]
    assert client.get(flow.HINTS).json()["pending"] == 0
    _decide(client, hint, "restore").raise_for_status()
    (restored,) = client.get(flow.HINTS).json()["hints"]
    assert restored["id"] == key
    result = (
        _decide(client, restored, action, confirmed_advice=True)
        .raise_for_status()
        .json()
    )
    (fact,) = client.get(BASE + "/facts").json()["facts"]
    assert fact["status"] == "unconfirmed" and fact["review_advice"] == "question"
    assert not fact["batch_eligible"]
    path = "/api/facts/" + result["fact_id"] + "/review"
    assert client.post(path, json={"status": "confirmed"}).status_code == 422


def test_context_question_does_not_depend_on_an_existing_pending_fact(client, engine, session):
    quote = "Тревога"
    upload(client, quote)
    work(engine)
    proposal = _record(quote, subject="unclear", review_reason="subject", quality_issue="subject")
    (key,), _ = _collect(session, proposal, full=True)
    assert _collect(session, proposal, full=True)[0] == [key]
    (hint,) = client.get(flow.HINTS).json()["hints"]
    assert hint["kind"] == "context" and hint["related_ids"] and not hint["can_add"]
    # При нескольких совпадениях единственной привязки больше нет.
    doc = session.scalar(select(Document))
    assert collect(session, doc, [proposal], {}, focused=False) == [key]


def test_advice_disagrees_with_confirmation_but_not_rejection(client, engine, session):
    text = "Тревога"
    upload(client, text)
    work(engine)
    (fact,) = client.get(BASE + "/facts").json()["facts"]
    approved = (
        client.post(
            "/api/facts/" + fact["id"] + "/review", json={"status": "confirmed"}
        )
        .raise_for_status()
        .json()
    )
    advice = _record(text, review_advice="unsupported", quality_issue="meaning")
    assert len(_collect(session, advice, full=True)[0]) == 1
    (pending,) = client.get(flow.HINTS).json()["hints"]
    assert pending["fact_id"] == approved["id"] and not pending["action"]
    client.post(
        "/api/facts/" + approved["id"] + "/review", json={"status": "rejected"}
    ).raise_for_status()
    assert not _collect(session, advice, full=True)[0]
    assert client.get(flow.HINTS).json()["pending"] == 0


def test_dismissed_advice_stays_closed_on_another_version_but_not_another_reason(
    client, engine, session
):
    text = "Тревога"
    upload(client, text)
    work(engine)
    (fact,) = client.get(BASE + "/facts").json()["facts"]
    advice = _record(text, review_advice="heading", quality_issue="meaning")
    assert _collect(session, advice, full=True)[0]
    (hint,) = client.get(flow.HINTS).json()["hints"]
    _decide(client, hint, "dismiss").raise_for_status()
    client.post(
        "/api/facts/" + fact["id"] + "/review", json={"status": "confirmed"}
    ).raise_for_status()
    assert _collect(session, advice, full=True) == ([], [])
    assert client.get(flow.HINTS).json()["pending"] == 0
    assert _collect(session, {**advice, "review_advice": "example"}, full=True)[0]
    (updated,) = client.get(flow.HINTS).json()["hints"]
    assert (
        updated["proposal"]["review_advice"] == "example"
        and updated["id"] != hint["id"]
    )


def test_same_correction_is_not_proposed_again_but_new_warning_survives(
    client, engine, session
):
    text = "Тревога"
    upload(client, text)
    work(engine)
    (fact,) = client.get(BASE + "/facts").json()["facts"]
    patch = {"author": "patient"}
    proposal = _record(text, model_suggestion=patch, quality_issue="author")
    assert len(_collect(session, proposal)[0]) == 1
    client.post(
        "/api/facts/" + fact["id"] + "/review",
        json={
            "status": "corrected",
            "changes": patch,
        },
    ).raise_for_status()
    assert not _collect(session, proposal)[0]
    assert client.get(flow.HINTS).json()["pending"] == 0
    assert len(_collect(session, {**proposal, "quality_issue": "denial"})[0]) == 1
