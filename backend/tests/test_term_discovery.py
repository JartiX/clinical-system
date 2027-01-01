"""Словарь не зависит от того, удалось ли извлечь все поля клинического факта."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.extraction.quote_alignment import EvidenceWindow
from app.extraction.term_discovery import TermDiscovery
from app.extraction.windows import Window
from app.models import AssistantHint, Fact, TerminologyProposal

from . import test_assistant_workflows as flow
from .test_facts_api import BASE, upload, work

client = flow.client
model = flow.model


def _response(kind, quote, term, **fields):
    attrs = {
        "subject": "patient", "label": term, "new_term": term,
        "negated": False, "negation_scope": "affirmed", "author": "patient", **fields,
    }
    return {"extractions": [{kind: quote, kind + "_attributes": attrs}]}


@pytest.mark.parametrize("kind, term, quote, extra", [
    ("medication", "тестолин", "Обсудили тестолин 25 мг", {"dose": "50 мг", "action": "prescribed"}),
    ("symptom", "звон в ушах", "Здесь указан звон в ушах", {"date": "2023-02-01"}),
    ("event", "смена работы", "Обсуждалась смена работы", {"intent": "actual"}),
    ("measurement", "Демопоказатель", "Демопоказатель 4 мг", {"amount": 99, "unit": "кг"}),
    ("diagnosis", "Учебный синдром", "Диагноз: Учебный синдром", {}),
])
def test_unverified_fields_allow_only_an_independent_term_hint(client, engine, session, model, kind, term, quote, extra):
    upload(client, quote + ".")
    work(engine)
    model.response = _response(kind, quote, term, **extra)
    initial = flow._submit(client, quote + ".", term)
    assert initial["count"] == 1
    assert flow._submit(client, quote + ".", term)["ids"] == initial["ids"]
    assert session.scalar(select(Fact)) is None
    assert session.scalar(select(TerminologyProposal)) is None
    (hint,) = client.get(flow.HINTS).json()["hints"]
    assert hint["kind"] == "term" and hint["action"] is None and not hint["can_add"]
    assert hint["quote"] == quote
    p = hint["proposal"]
    assert p["label"] == term and p["fact_type"] == kind and p["term_only"]
    assert not set(p).intersection({"dose", "action", "frequency", "intent", "negated", "amount", "unit", "date", "code"})
    path = flow.HINTS + "/" + hint["id"]
    for decision in ("add", "manual", "patient", "other"):
        assert client.post(path, json={"decision": decision, "revision": hint["revision"]}).status_code == 409
    client.post(path, json={"decision": "dismiss", "revision": hint["revision"]}).raise_for_status()
    assert flow._submit(client, quote + ".", term)["count"] == 0
    assert not client.get(flow.HINTS).json()["pending"]
    client.post(path, json={"decision": "restore"}).raise_for_status()
    assert client.get(flow.HINTS).json()["pending"] == 1
    assert len(session.scalars(select(AssistantHint)).all()) == 1


@pytest.mark.parametrize("text, phrase, kind", [
    ("В записи есть упоминание", "Другое слово", "symptom"),
    ("Изменился рисунок кожи", "рисунок", "diagnosis"),
    ("Короткая фраза", "Корот", "symptom"),
    ("Короткая фраза", "фраза", "unknown"),
    ("Проверены признаки ■■■", "признаки", "event"),
    ("Лечение продолжается", "Лечение", "medication"),
    ("Анализ 20 мг", "20 мг", "measurement"),
    ("Я принимаю тестолин", "принимаю тестолин", "medication"),
    ("Пациент обратился", "Пациент", "symptom"),
    ("слово и слово", "слово", "measurement"),
])
def test_no_term_without_independent_literal(text, phrase, kind):
    discovery = TermDiscovery(SimpleNamespace(patient=None))
    discovery.consider(EvidenceWindow(text, Window(0, 0, len(text)), [], []), kind, text, {"new_term": phrase})
    assert not discovery.items


def test_hidden_quote_is_never_recovered_as_term():
    quote = "Обсудили тестолин"
    collector = TermDiscovery(SimpleNamespace(patient=None))
    collector.consider(EvidenceWindow(quote, Window(0, 0, len(quote)), [(10, 11)], []),
                       "medication", quote, {"new_term": "тестолин"})
    assert not collector.items


def test_alias_stays_a_suggestion_even_if_the_fact_is_rejected(client, engine, session, model):
    quote = "По утрам руки ходуном ходят"
    literal = "руки ходуном ходят"
    upload(client, quote + ".")
    work(engine)
    model.response = {"extractions": [
        flow._symptom(quote, "Тремор", alias_candidate=literal, date="2020-01-01")
    ]}
    flow._submit(client, quote + ".", literal)
    (hint,) = client.get(flow.HINTS).json()["hints"]
    assert hint["kind"] == "term"
    assert hint["proposal"]["alias_candidate"]["code"] == "tremor"
    assert session.scalar(select(TerminologyProposal)) is None
    assert not client.get(BASE + "/facts").json()["facts"]


def test_no_second_dictionary_hint_when_one_fact_contains_the_same_phrase(client, engine, model):
    text = "Ощущаю звон в ушах"
    literal = "звон в ушах"
    upload(client, text + ".")
    work(engine)
    model.response = _response("symptom", text, literal, date="2020-01-01")
    model.response["extractions"].extend(_response("symptom", text, literal)["extractions"])
    flow._submit(client, text + ".", literal)
    (hint,) = client.get(flow.HINTS).json()["hints"]
    assert hint["kind"] == "proposal" and hint["proposal"]["term_candidate"] == literal
