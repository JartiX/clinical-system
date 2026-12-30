"""Сверка смысла не меняет источник и не заменяет решение врача."""

import json
from types import SimpleNamespace

import pytest

from app.config import settings
from app.extraction.meaning import Observation, annotate, review_window
from app.extraction.model import model_candidates
from app.extraction.windows import Window


def candidate(kind="symptom", label="голова", **fields):
    return dict(fact_type=kind, label=label, author="patient", negated=False, precision="unknown", **fields)


def test_same_subject_contract_in_both_passes():
    for fields in ({"subject": "patient"}, {"person": "patient"}, {"subject": "patient", "person": "patient"}):
        assert Observation.model_validate(dict(i=0, issue="subject", **fields)).person == "patient"
    with pytest.raises(ValueError):
        Observation.model_validate({"i": 0, "issue": "subject", "subject": "patient", "person": "other"})
    assert Observation.model_validate({"i": 0, "issue": "intent", "intent": "mention"}).issue == "action"
    with pytest.raises(ValueError):
        Observation.model_validate({"i": 0, "issue": "intent", "intent": "unknown"})


def test_proposal_requires_exact_evidence_and_never_approves():
    item = candidate()
    quote = "Утром тяжёлая голова."
    annotate(item, Observation(i=0, issue="meaning", literal="боль в голове"), quote)
    assert "model_suggestion" not in item
    annotate(item, Observation(i=0, issue="incomplete", literal="тяжёлая голова"), quote)
    assert item["label"] == "голова" and item["model_suggestion"] == {"label": "тяжёлая голова"}
    assert item["review_reason"] == "meaning" and "status" not in item
    other = candidate()
    annotate(other, Observation(i=0, issue="subject", person="other", literal="тяжёлая голова"), quote)
    assert other["subject"] == "other" and "model_suggestion" not in other
    drug = candidate("medication", "препарат", intent="mention", action="mention")
    annotate(drug, Observation(i=0, issue="action", action="prescribed"), "Назначен препарат.")
    assert drug["model_suggestion"] == {"action": "prescribed"} and drug["intent"] == "mention"
    unrelated = candidate("medication", "препарат", intent="actual", action="taking")
    annotate(unrelated, Observation(i=0, issue="meaning", action="not_taking", negated=True), "Раньше пил препарат.")
    assert "model_suggestion" not in unrelated and not unrelated["negated"]
    plan = candidate("event", "Осмотр", intent="prescription")
    annotate(plan, Observation(i=0, issue="action", intent="mention"), "Рекомендован осмотр.")
    assert "model_suggestion" not in plan and plan["intent"] == "prescription"


@pytest.mark.parametrize("reply", [
    [{"i": 0, "issue": "meaning", "diagnosis": "Не разрешён"}],
    [{"i": 0, "issue": "denial", "negated": True}, {"i": 0, "issue": "action"}],
    [{"i": 1, "issue": "meaning"}], [{"i": False, "issue": "meaning"}], "текст",
])
def test_untrusted_or_duplicate_answer_never_overwrites_or_sends_hidden_text(reply):
    doc = SimpleNamespace(text="Скрыто. Голова тяжёлая.")
    item = candidate(label="Голова", start=8, end=len(doc.text))
    hidden = candidate(label="Скрыто", start=0, end=6)
    window = Window(0, 0, len(doc.text))

    def complete(prompt, **options):
        assert options["review"] and "Скрыто" not in prompt
        gateway.calls.append({})
        return json.dumps({"findings": reply})

    gateway = SimpleNamespace(complete=complete, calls=[])
    review_window(gateway, doc, window, "■■■■■■. Голова тяжёлая.", [item, hidden], [])
    assert not item["negated"] and item["review_reason"] == "meaning"
    assert "model_suggestion" not in item and "review_reason" not in hidden
    assert gateway.calls[-1] == {"review_incomplete": True, "meaning_review": True}


def test_second_pass_uses_same_window_and_does_not_confirm_plan(monkeypatch):
    monkeypatch.setattr(settings, "model_review", True)
    doc = SimpleNamespace(text="Направление на обследование.", doc_type="clinical_note",
                          doc_date=None, data_class="synthetic")
    item = candidate("event", "обследование", start=0, end=len(doc.text))
    item["author"] = "clinician"
    gateway = SimpleNamespace(calls=[], data_class="synthetic")

    def complete(prompt, **kwargs):
        gateway.calls.append({})
        assert doc.text in prompt and kwargs == {"review": True}
        return json.dumps({"findings": [{"i": 0, "issue": "action", "intent": "prescription"}]})

    gateway.complete = complete
    monkeypatch.setattr("app.extraction.model.request_extractions", lambda *a, **k: [])
    assert model_candidates(doc, gateway, [item]) == ([], 0)
    assert item["model_suggestion"] == {"intent": "prescription"} and not item.get("intent")
