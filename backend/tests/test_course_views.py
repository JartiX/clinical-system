"""Отбор оснований для просмотра предварительных курсов."""

import pytest

from app.facts.courses import course_views, summarize


def medication(**changes):
    return {
        "id": "rx", "fact_type": "medication", "label": "Тестолин", "code": None,
        "source_method": "model", "term_candidate": "тестолин", "status": "unconfirmed",
        "subject": "patient", "review_reason": "meaning", "dose": "25 мг",
        "action": "prescribed", "intent": "prescription", "date": "2025-03-10", "precision": "day",
        "sources": [{"doc_id": "doc", "quote": "Назначен тестолин 25 мг"}],
        **changes,
    }


def test_direct_model_extraction_is_visible_for_review_with_its_own_basis():
    prescription = medication()
    intake = medication(id="use", action="taking", intent="actual", sources=[
        {"doc_id": "conversation", "quote": "Принимаю тестолин 25 мг"},
    ])
    result = course_views([prescription, intake])
    assert not result["excluded"] and not result["verified"]
    assert {course["basis"]: course["fact_ids"] for course in result["preliminary"]} == {
        "actual": ["use"], "prescribed": ["rx"],
    }
    assert summarize([prescription, intake]) == {"courses": [], "conflicts": []}


@pytest.mark.parametrize(("changes", "reason"), [
    ({"review_reason": "subject"}, "subject"),
    ({"subject": "other"}, "subject"),
    ({"quality_issue": "action"}, "action"),
    ({"quality_issue": "dose"}, "dose"),
    ({"quality_issue": "denial"}, "denial"),
    ({"model_suggestion": {"dose": "50 мг"}}, "proposal"),
    ({"review_advice": "unsupported"}, "proposal"),
    ({"action": "mention", "intent": "mention"}, "action"),
    ({"action": "taking", "intent": "prescription"}, "action"),
    ({"uncertain": True}, "uncertain"),
    ({"negated": True}, "negated"),
    ({"action": "not_taking", "intent": "actual", "negated": True}, "not_taking"),
    ({"action": "taking", "intent": "actual", "intake_period": "past"}, "historical_interval"),
    ({"sources": []}, "no_source"),
    ({"status": "rejected"}, "rejected"),
])
def test_ambiguous_or_excluded_fact_cannot_extend_a_course(changes, reason):
    accepted = medication(id="accepted", status="confirmed", review_reason=None, date="2025-03-01")
    disputed = medication(**changes)
    result = course_views([accepted, disputed])
    assert result["preliminary"] == result["verified"]
    assert result["preliminary"][0]["fact_ids"] == ["accepted"]
    assert result["excluded"] == [{"fact_id": "rx", "reason": reason}]
