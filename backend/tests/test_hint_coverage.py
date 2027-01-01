"""Подсказка и извлечённый факт с тем же основанием в одной карте."""

import pytest
from sqlalchemy import select

from app.models import AssistantHint, Fact

from . import test_hint_repeat_decisions as flow
from .test_facts_api import BASE

client = flow.client
model = flow.model
context = flow.context


def _count(client, expected):
    queue = client.get(flow.HINTS).raise_for_status().json()
    view = client.get(BASE + "/facts").raise_for_status().json()
    assert queue["pending"] == len(queue["hints"]) == view["assistant_pending"] == expected
    return queue["hints"]


def test_full_review_hides_exact_repeat_without_discarding_it(client, session, engine, context):
    (before,) = _count(client, 1)
    assert before["action"] == "patient"
    (fact,) = flow._full(client, engine)
    assert fact["subject"] == "unclear" and fact["review_reason"] == "subject"
    _count(client, 0)
    stored = session.scalar(select(AssistantHint))
    assert stored.decision is None
    assert flow._decision(client, before, "other").status_code == 409
    assert not flow.flow._submit(client, flow.TEXT, flow.QUOTE)["count"]
    _count(client, 0)
    current = session.scalar(select(Fact).where(Fact.is_current))
    current.is_current = False
    session.commit()
    (restored,) = _count(client, 1)
    assert restored["id"] == before["id"] and restored["action"] == "patient"
    flow._decision(client, restored, "other").raise_for_status()
    _count(client, 0)


@pytest.mark.parametrize("difference", [
    {"author": "patient"},
    {"subject": "other"},
    {"quality_issue": "incomplete"},
    {"frequency": "утром"},
    {"negated": True, "negation_scope": "denied"},
    {"_subject_evidence": {"start": 0, "end": 4}},
])
def test_distinct_context_warning_or_correction_remains_visible(client, session, engine, context, difference):
    (fact,) = flow._full(client, engine)
    hint = session.scalar(select(AssistantHint))
    hint.proposal = {**hint.proposal, **difference}
    session.commit()
    (current,) = _count(client, 1)
    assert current["fact_id"] == fact["id"] and current["kind"] == "context"
    flow._decision(client, current, "other").raise_for_status()
    _count(client, 0)
