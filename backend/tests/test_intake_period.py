"""Период фактического приёма в решениях врача, курсах и сравнении."""

from datetime import date
from types import SimpleNamespace

import pytest

from app.assistant.grouping import group_facts
from app.assistant.hint_resolution import new_information
from app.assistant.review import _questions
from app.facts.courses import summarize
from app.facts.evidence import fact_key
from app.facts.model_fields import fact_records
from app.facts.repetitions import groups_for
from app.facts.schema import Correction, Fields, corrected_value
from app.hypotheses.suggestions import _decision
from app.models import Fact

from . import test_facts_api

client = test_facts_api.client


def intake(key, **overrides):
    return {
        "id": key,
        "label": "Сертралин",
        "code": "N06AB06",
        "fact_type": "medication",
        "action": "taking",
        "intent": "actual",
        "intake_period": "past",
        "author": "patient",
        "negated": False,
        "date": "2025-03-10",
        "precision": "day",
        "date_origin": "document",
        "status": "confirmed",
        "dose": "25 мг",
        "sources": [
            {
                "doc_id": key,
                "fragment_id": key,
                "doc_date": "2025-03-10",
                "start": 0,
                "end": 14,
                "quote": "Сертралин 25 мг",
            }
        ],
        **overrides,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"fact_type": "event"},
        {"action": "stop"},
        {"intent": "prescription"},
        {"action": "mention"},
    ],
)
def test_period_compatible_only_with_actual_intake(changes):
    original = intake("old")
    assert corrected_value(original, changes)["intake_period"] is None
    with pytest.raises(ValueError):
        corrected_value(original, {**changes, "intake_period": "current"})
    for model in (Fields, Correction):
        with pytest.raises(ValueError):
            model.model_validate({k: v for k, v in (original | changes).items() if k in model.model_fields})


def test_correction_normalizes_before_period_validation():
    original = intake("1", action="mention", intent="mention", intake_period=None)
    past = corrected_value(original, {"action": "taking", "intake_period": "past"})
    assert past["intent"] == "actual" and past["date"] is None and past["precision"] == "unknown"
    absent = corrected_value(past, {"intake_period": "current", "negated": True})
    assert absent["action"] == "not_taking" and absent["intake_period"] == "current"
    assert corrected_value(absent, {"intake_period": None})["intake_period"] is None
    with pytest.raises(ValueError):
        corrected_value(past, {"intake_period": "future"})


@pytest.mark.parametrize("term", [False, True])
def test_separate_keys_and_hints(term):
    old = intake("1")
    if term:
        old.update(term_position=0, term_candidate=old["label"])
    now = {
        **old,
        "intake_period": "current",
        "sources": intake("2")["sources"],
        "id": "2",
    }
    legacy = {key: value for key, value in old.items() if key != "intake_period"}
    assert fact_key(legacy, "doc") == fact_key(dict(legacy, intake_period=None), "doc")
    assert len({fact_key(x, "doc") for x in (old, now, legacy)}) == 3
    assert groups_for([old, now]) == []
    assert new_information(now, Fact(fact_type="medication", code=old["code"], value=old))


@pytest.mark.parametrize("past_date", [None, "2025-03-10"])
def test_undated_history_is_not_an_open_course_or_conflict(past_date):
    past = intake("old", date=past_date)
    now = intake("now", action="not_taking", negated=True, intake_period="current")
    assert summarize([past, now]) == {"courses": [], "conflicts": []}
    (group,) = group_facts([past, now], [])
    assert not group["changes"] and not group["conflicts"]
    assert group["selection"] == {"ids": ["old"], "task": "clarify"}
    legacy = summarize([dict(past, intake_period=None), now])
    assert legacy["courses"] and bool(legacy["conflicts"]) == bool(past_date)


def test_closed_history_does_not_merge_across_short_gap():
    past = intake(
        "old",
        date_origin="text",
        date="2025-03-01",
        end_date="2025-03-09",
        end_precision="day",
    )
    now = intake("now", intake_period="current")
    result = summarize([past, now], gap_days=5)
    old, active = result["courses"]
    assert old["end"] == "2025-03-09" and old["fact_ids"] == ["old"]
    assert active["end"] is None and active["fact_ids"] == ["now"]
    assert not result["conflicts"]
    assert not summarize([dict(past, end_date=None)])["courses"]


def test_external_projection_uses_period_and_no_free_text():
    def example(**fields):
        return Fact(
            fact_type="medication",
            code="N06AB06",
            negated=fields.get("negated", False),
            occurred_start=date(2025, 3, 10),
            occurred_precision="day",
            value=intake("old", label="Закрытый текст", reason="Закрытый текст", **fields),
        )

    before = example()
    now = example(intake_period="current", action="not_taking", negated=True)
    packet = fact_records({"A": before, "B": now})
    assert "Закрытый" not in str(packet)
    assert packet["A"]["intake_period"] == "past" and "day" not in packet["A"]
    assert packet["B"]["intake_period"] == "current" and packet["B"]["day"] == 0
    assert not list(_questions("discrepancies", packet))
    before.occurred_start = date(2025, 3, 1)
    before.occurred_end = date(2025, 3, 5)
    before.value.update(date_origin="text", date="2025-03-01", end_date="2025-03-05", end_precision="day")
    dated = fact_records({"A": before, "B": now})
    assert dated["A"]["end_day"] == 4 and dated["B"]["day"] == 9
    assert not list(_questions("discrepancies", dated))
    assert ("action", ["A", "B"]) in list(_questions("changes", dated))
    with pytest.raises(ValueError):
        fact_records({"A": example(intake_period="Закрытый текст")})


def test_tolerability_needs_evidence_in_the_past_interval():
    rows = {
        "M": {"type": "medication", "intent": "actual", "action": "taking", "intake_period": "past"},
        "S": {"type": "symptom", "day": 12},
    }
    for row in rows.values():
        row.update(negated=False, uncertain=False, missing=False, term="Тест")
    facts = {k: SimpleNamespace(id=k) for k in rows}
    proposal = SimpleNamespace(pro=["M", "S"], contra=[], kind="tolerability", citations=[], missing="timing")
    with pytest.raises(ValueError):
        _decision(proposal, rows, facts, {})
    rows["M"].update(day=3, end_day=8)
    with pytest.raises(ValueError):
        _decision(proposal, rows, facts, {})
    rows["S"]["day"] = 6
    assert _decision(proposal, rows, facts, {})["pro"] == ["M", "S"]


def test_review_and_transfer(client, engine):
    test_facts_api.upload(client, "Принимаю сертралин 25 мг.", name="беседа 2025-03-10.txt")
    test_facts_api.work(engine)
    url = test_facts_api.BASE + "/facts"
    (row,) = client.get(url).json()["facts"]
    assert row["action"] == "taking"
    draft = {
        "id": row["id"],
        "version": row["version"],
        "status": "corrected",
        "changes": {"intake_period": "past"},
    }
    package = client.post(url + "/export", json={"drafts": [draft]}).json()
    assert client.post(url + "/import", json=package).json() == {
        "drafts": [draft],
        "unchanged": 0,
    }
    response = client.post(
        f"/api/facts/{row['id']}/review",
        json={
            "status": "corrected",
            "changes": draft["changes"],
            "verified_context": True,
        },
    )
    response.raise_for_status()
    view = client.get(url).json()
    (updated,) = view["facts"]
    assert updated["intake_period"] == "past" and not view["courses"]
    assert updated["version"] == row["version"] + 1
    assert client.post(url + "/import", json=package).json() == {
        "drafts": [],
        "unchanged": 1,
    }
    assert client.post(url + "/export", json={}).json()["decisions"] == [draft]
