"""Контекст утверждений в вымышленных записях осмотра."""

from datetime import date

import pytest

from app.extraction.rules import extract
from app.extraction.subject_context import stale_subject_evidence

from .test_model_context import _read


def _exam(text):
    return extract(text, date(2026, 1, 15), "psychiatric_exam")


@pytest.mark.parametrize(
    "intro, ambiguous",
    [
        ("", False),
        ("Выраженные отёки конечностей и лица. ", False),
        ("У третьего лица тремор. ", True),
        ("Переживает за брата. ", False),
        ("Со слов сестры, у пациентки тревога. ", False),
        ("У отца тревога. У пациентки тремор. ", False),
        ("У сестры бессонница. ", True),
    ],
)
def test_complaint_in_clinical_record(intro, ambiguous):
    quote = (
        "Также жалобы на слабость, сонливость. Сообщает, что спит до 14 часов в сутки."
    )
    text = intro + quote
    (proposal,), rejected = _read(
        text,
        quote=quote,
        doc_type="psychiatric_exam",
        kind="symptom",
        label="слабость",
        new_term="слабость",
        subject="patient",
        author="patient",
        negated=False,
        negation_scope="affirmed",
    )
    assert not rejected
    local = next(f for f in _exam(text) if f["code"] == "sleepiness")
    for item in (proposal, local):
        assert item.get("subject", "patient") == ("unclear" if ambiguous else "patient")
        assert (item.get("review_reason") == "subject") == ambiguous
    if ambiguous:
        span = proposal["_subject_evidence"]
        assert text[span["start"] : span["end"]] == intro.strip()


@pytest.mark.parametrize(
    "intro, stale",
    [
        ("Отёки конечностей и лица.", True),
        ("У сестры отёки лица.", False),
        ("У третьего лица бессонница.", False),
        ("Доверенные лица.", False),
        ("Она описывает отёки лица.", False),
        ("Бессонница.", False),
    ],
)
def test_stored_subject_evidence_is_rechecked_against_both_sentences(intro, stale):
    text = intro + " Также жалобы на сонливость."
    old = {
        "subject": "unclear",
        "author": "patient",
        "fact_type": "symptom",
        "_subject_evidence": {"start": 0, "end": len(intro)},
    }
    assert stale_subject_evidence(text, len(intro) + 1, len(text), old) == stale
    assert not stale_subject_evidence(
        text, len(intro) + 1, len(text), {**old, "subject": "other"}
    )


def test_patient_speaking_about_relative_does_not_make_symptom_their_own():
    quote = "У брата тремор"
    assert not _exam(quote)
    assert _read(
        quote, kind="symptom", doc_type="psychiatric_exam", author="patient"
    ) == ([], 1)


def test_denial_applies_to_one_variant_only():
    text = (
        "Тревогу описывает как ситуативную (переживания за ребёнка, рабочие вопросы), "
        "отрицает наличие беспричинной тревоги."
    )
    affirmed, limited = _exam(text)
    assert affirmed["code"] == limited["code"] == "anxiety"
    assert not affirmed["negated"] and not affirmed.get("review_reason")
    assert limited["negated"] and limited["review_reason"] == "meaning"
    assert limited["quality_issue"] == "denial"


def test_relative_timing_does_not_date_subsequent_symptoms():
    text = "В марте 2020 года был эпизод лихорадки, после которого астения и сонливость усилились"
    facts = _exam(text)
    assert [f["code"] for f in facts] == ["fatigue", "sleepiness"]
    assert all(f["date"] is None and f["date_origin"] == "unknown" for f in facts)
    assert _read(
        text,
        kind="symptom",
        label="Сонливость",
        doc_type="psychiatric_exam",
        date="2020-03-01",
        precision="month",
    ) == ([], 1)
    dated = _exam(text.replace("которого", "которого в июне 2021 года"))
    assert [f["date"] for f in dated] == ["2021-06-01", "2021-06-01"]


@pytest.mark.parametrize(
    "plan", ["При сильной тревоге обратиться к врачу", "При тревоге — отдых"]
)
def test_condition_is_not_a_confirmed_symptom(plan):
    (condition,) = _exam(plan)
    assert condition["uncertain"] and condition["quality_issue"] == "condition"
    assert _read(plan, kind="symptom", label="Тревога", uncertain=True) == ([], 1)
    for history in (
        "При сильной тревоге обратился к врачу",
        "При тревоге — обратился к врачу",
    ):
        (actual,) = _exam(history)
        assert not actual["uncertain"] and not actual.get("review_reason")
