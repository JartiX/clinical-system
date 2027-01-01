"""Контекст пациента и точные границы независимых утверждений."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.assistant.hint_resolution import covered, subject_view
from app.assistant.hints import collect, pending, pending_count
from app.extraction.occurrences import bind_repeats
from app.extraction.proposals import merge_proposals
from app.extraction.rules import extract
from app.facts.evidence import fact_key
from app.models import Document

from . import test_facts_api

client = test_facts_api.client


def statement(text, **extra):
    return {
        "start": 0, "end": len(text), "fact_type": "symptom", "label": "Тревога", "code": "anxiety",
        "subject": "unclear", "model_subject": "patient", "author": "informant", "review_reason": "subject",
        "precision": "unknown", "negated": False, "uncertain": False, **extra,
    }


def test_recipient_does_not_duplicate_author_review():
    text = "Сестре сообщает, что испытывает тревогу, когда бывает в местах скопления людей"
    doc = SimpleNamespace(text=text, doc_type="progress_note", fragments=[SimpleNamespace(id=1)])
    items = extract(text, None, doc.doc_type)
    proposal = subject_view(doc, statement(text))
    merge_proposals(items, [proposal])
    (item,) = items
    assert item["subject"] == "patient" and item["review_reason"] == "meaning"
    assert item["quality_issue"] == "author" and item["author"] == "clinician"
    fact = SimpleNamespace(
        fact_type="symptom", code="anxiety", value=item, confirmation_status="unconfirmed",
        sources=[SimpleNamespace(fragment_id=1, quote_start=0, quote_end=len(text))],
    )
    assert covered(doc, proposal, fact)
    assert not covered(doc, {**proposal, "negated": True}, fact)


@pytest.mark.parametrize("text", [
    "Сестра сообщает, что испытывает тревогу, когда бывает в местах скопления людей",
    "Сестре сообщает, что у отца тревога, когда он бывает в гостях",
    "Сестре сообщает, что у неё тревога",
    "Сестре сообщает, что тревога у ■■■",
    "Сестре сообщает, что у матери тревога, когда возникает тревога у отца",
    "Сестре сообщает, что испытывает тревогу?",
    "Сестре сообщает, что испытывает тревогу после лечения брата",
])
def test_recipient_cannot_override_owner(text):
    doc = SimpleNamespace(text=text, doc_type="progress_note")
    assert subject_view(doc, statement(text))["subject"] == "unclear"


def test_interview_has_separate_contexts():
    text = "Тревога перед поездкой. Тревога на занятиях. Тревога перед поездкой."
    doc = SimpleNamespace(text=text, doc_type="interview_transcript", logical_key="test", fragments=[])
    rows = extract(text, None, doc.doc_type)
    bind_repeats(doc, rows, {})
    first, second, repeat = [fact_key(row, doc.logical_key) for row in rows]
    assert first == repeat and first != second
    assert all(row.get("review_reason") == "meaning" for row in rows[:2])


def test_administrative_fields_are_not_one_clinical_assertion():
    text = (
        "КК по обследованию работников Дата: ■■■Дата планируемой госпитализации: ■■■"
        "Вид обращения: основной Диагноз: F41.1"
    )
    (row,) = extract(text, None, "administrative_record")
    assert text[row["start"]:row["end"]] == "Диагноз: F41.1"
    assert row["fact_type"] == "diagnosis" and row["review_reason"] == "meaning"
    assert not row["uncertain"] and row["author"] == "unknown"


@pytest.mark.parametrize("prefix", [
    "Выписка матери", "У отца", "Со слов брата", "Владелец ■■■", "Возможно", "Семейный анамнез",
])
def test_administrative_owner_or_uncertainty_is_not_erased(prefix):
    text = f"КК по обследованию работников Дата: ■■■ Поле: {prefix} Диагноз: F41.1"
    rows = extract(text, None, "administrative_record")
    assert not any(row.get("subject") == "patient" and not row["uncertain"] for row in rows)


def test_prior_actor_visible_but_not_automatically_asserted(client, engine, session):
    prior = "Родственники рассказали о событиях в школе и семейных обстоятельствах в течение учебного года."
    quote = "Страх людей возник позднее"
    text = prior + " " + quote
    test_facts_api.upload(client, text)
    test_facts_api.work(engine)
    doc = session.scalar(select(Document))
    item = statement(text, start=text.index(quote), label="Страх людей", code=None, author="clinician")
    assert collect(session, doc, [item], {}, focused=True)
    session.flush()
    result = pending(session, doc.patient)
    assert result["pending"] == pending_count(session, doc.patient) == 1
    (hint,) = result["hints"]
    assert hint["before"].strip() == prior and hint["quote"] == quote
    assert hint["proposal"]["subject"] == "unclear" and hint["action"] == "patient"
