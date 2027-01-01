"""Проверка опоры и владельца отдельных пунктов на вымышленных перечнях."""

from types import SimpleNamespace

import pytest

from app.extraction.subject_context import (
    complaint_subject,
    patient_subject_supported,
    term_anchor,
)


def _item(text, **fields):
    return {
        "start": 0, "end": len(text), "fact_type": "symptom", "author": "patient",
        "label": "Тревога", "code": "anxiety", **fields,
    }


def test_absolute_anchor_identifies_only_one_occurrence_in_quote():
    text = "Тревога. Жалобы на тревогу, у сестры тревога."
    pos = text.index("тревогу")
    item = _item(text, start=text.index("Жалобы"))
    assert term_anchor(text, item) is None
    for location in ({"term_position": pos}, {"_literal_span": (pos, pos + 7)}):
        bound = {**item, **location}
        assert term_anchor(text, bound) == (pos, pos + 7)
        assert complaint_subject(text, "progress_note", bound) == "patient"
    other = {**item, "term_position": text.rindex("тревога")}
    assert complaint_subject(text, "progress_note", other) == "other"
    assert term_anchor(text, {**other, "_literal_span": (pos, pos + 7)}) is None
    assert term_anchor(text, {**item, "term_position": 0}) is None


@pytest.mark.parametrize("term", ["дрожание рук", "тревогу", "плохой сон"])
@pytest.mark.parametrize("aside", ["«снятся люди, знакомые лица»", '"снятся люди"', "(снятся люди)"])
def test_parenthetical_description_does_not_change_owner(term, aside):
    text = f"Осмотр. Жалобы на дрожание рук, тревогу {aside}, плохой сон."
    item = _item(text, start=text.index("Жалобы"), code=None, term_candidate=term)
    assert complaint_subject(text, "psychiatric_exam", item) == "patient"
    assert patient_subject_supported(SimpleNamespace(text=text, doc_type="progress_note"), item)


@pytest.mark.parametrize("text", [
    "Жалобы на дрожь, тревогу за сына, бессонницу.",
    "Жалобы на дрожь, тревогу, у брата усталость.",
    "Жалобы на дрожь, у сестры усталость, у пациента тревога.",
])
def test_explicit_patient_complaint(text):
    assert complaint_subject(text, "progress_note", _item(text)) == "patient"


@pytest.mark.parametrize("text", [
    "Жалобы матери на тревогу, бессонницу.",
    "Жалобы на дрожь, у сестры бессонница, тревога.",
    "Жалобы на дрожь, сестра жалуется на тревогу.",
    "Жалобы на дрожь, тревога (у брата).",
    "Жалобы на дрожь, усталость «у сына тревога».",
    "Жалобы на дрожь, усталость «мать: тревога».",
    "Жалобы на дрожь, тревога сына.",
    "Жалобы на дрожь, у неё тревога.",
    "У мужа слабость. Жалобы на дрожь, тревогу.",
    "Мать: Жалобы на дрожь, тревогу.",
    "Со слов матери, жалобы на дрожь, тревогу.",
    "Жалобы на дрожь, тревогу?",
    "Жалобы на дрожь, у ■■■ тревога.",
])
def test_other_person_or_incomplete_statement(text):
    item = _item(text, start=text.index("тревог"))
    assert complaint_subject(text, "progress_note", item) != "patient"
    assert not patient_subject_supported(SimpleNamespace(text=text, doc_type="progress_note"), item)


def test_literal_cannot_confirm_unmentioned_code_or_partial_word():
    text = "Жалобы на дрожь, плохой сон."
    item = _item(text, term_literal="дрожь", term_position=text.index("дрожь"))
    assert term_anchor(text, item) is None
    assert complaint_subject(text, "progress_note", item) is None
    assert not patient_subject_supported(SimpleNamespace(text=text, doc_type="progress_note"), item)
    assert term_anchor(text, _item(text, code=None, term_literal="дрож", end=text.index("ь"))) is None


def test_list_cannot_override_reported_speaker_or_explicit_owner():
    text = "Жалобы на дрожь, тревогу."
    assert complaint_subject(text, "interview_transcript", _item(text)) is None
    for values in ({"author": "informant"}, {"model_subject": "other"}, {"subject": "other"},
                   {"_subject_evidence": {"start": 0, "end": 1}}, {"quality_issue": "author"}):
        assert complaint_subject(text, "progress_note", _item(text, **values)) is None
