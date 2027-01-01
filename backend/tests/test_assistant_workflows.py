"""Путь от точного выделения к проверке. Все тексты вымышлены."""

import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import delete, select

from app.assistant.fragments import FragmentPlan
from app.config import settings
from app.documents import edit_document
from app.extraction.model import model_candidates
from app.extraction.windows import Window
from app.files import delete_file, restore_file, retract_file
from app.model_gateway import Gateway
from app.models import AssistantHint, Document, Fact, LoginSession, SourceFile

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
HINTS = BASE + "/assistant/hints"
REVIEW = BASE + "/assistant/review"


@pytest.fixture
def model(client, monkeypatch):
    state = SimpleNamespace(calls=[], response={"extractions": []})
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "demo")

    def complete(self, prompt, **kwargs):
        state.calls.append(prompt)
        return json.dumps(state.response, ensure_ascii=False)

    monkeypatch.setattr(Gateway, "complete", complete)
    return state


def _symptom(text, label, **attrs):
    return {
        "symptom": text,
        "symptom_attributes": {
            "subject": "patient",
            "author": "patient",
            "label": label,
            "negated": False,
            "negation_scope": "affirmed",
            **attrs,
        },
    }


def _plan(client, text, selected):
    (doc,) = client.get(BASE + "/documents").json()
    start = text.index(selected)
    body = {"quote": selected, "start": start, "end": start + len(selected), "version": doc["version"]}
    url = BASE + "/documents/" + doc["id"] + "/assist"
    preview = client.post(url, json=body).raise_for_status().json()
    return url, {**body, "confirmed": True, "token": preview["token"]}, preview


def _submit(client, text, selected):
    url, body, _ = _plan(client, text, selected)
    return client.post(url, json=body).raise_for_status().json()


def test_omissions_are_scoped_to_the_preview_and_create_only_hints(client, engine, session, model):
    selected = "Кожные покровы чистые."
    text = "Соседнее предложение. " + selected + " Другое наблюдение."
    upload(client, text, "консультация 2025-03-05.txt")
    work(engine)
    url, body, _ = _plan(client, text, selected)
    assert client.post(url, json={**body, "omissions": True}).status_code == 409
    assert not model.calls
    selection = {k: body[k] for k in ("version", "start", "end", "quote")}
    selection["omissions"] = True
    preview = client.post(url, json=selection).raise_for_status().json()
    point = {"missing": "observation", "author": "clinician", "subject": "patient"}
    model.response = {"findings": [{**point, "ref": 1}, {**point, "ref": 2},
                                  {**point, "quote": "Другое наблюдение."}]}
    response = client.post(url, json={**selection, "confirmed": True, "token": preview["token"]})
    result = response.raise_for_status().json()
    assert result["count"] == 1 and result["discarded"] == 2 and len(model.calls) == 1
    assert session.scalar(select(Fact)) is None
    (hint,) = client.get(HINTS).json()["hints"]
    assert hint["quote"] == selected and hint["can_add"]


def test_scoped_observation_preserves_the_whole_sentence(client, engine, model):
    phrase = "Дыхание ровное, хрипов нет."
    upload(client, phrase, "консультация 2025-03-05.txt")
    work(engine)
    url, body, _ = _plan(client, phrase, phrase)
    selected = {k: body[k] for k in ("version", "start", "end", "quote")}
    selected["omissions"] = True
    plan = client.post(url, json=selected).raise_for_status().json()
    model.response = {"findings": [
        {"missing": "observation", "author": "clinician", "subject": "patient", "quote": part}
        for part in ("Дыхание ровное", "хрипов нет")
    ]}
    result = client.post(url, json={**selected, "token": plan["token"], "confirmed": True})
    assert result.raise_for_status().json()["count"] == 1
    (hint,) = client.get(HINTS).json()["hints"]
    assert hint["quote"] == phrase


def test_explicit_alias_review_lifecycle_without_automatic_fact(client, engine, session, model, content):
    quote = "По утрам руки ходуном ходят"
    phrase = "руки ходуном ходят"
    text = (
        "Врач: Что вас беспокоит?\nПациент: "
        + quote
        + ".\nВрач: Когда это началось?\nНе передавать дальнюю реплику."
    )
    upload(client, text, "беседа 2025-03-05.txt")
    work(engine)
    model.response["extractions"] = [_symptom(quote, "Тремор", alias_candidate=phrase)]
    url, body, plan = _plan(client, text, phrase)
    assert not model.calls and plan["route"] == "synthetic" and plan["context"].startswith("Врач:")
    assert plan["context"].endswith("Когда это началось?") and "дальнюю" not in plan["context"]
    result = client.post(url, json=body).raise_for_status().json()
    assert result["count"] == 1 and not result["discarded"]
    assert session.scalar(select(Fact)) is None and len(model.calls) == 1
    assert f"символы с {text.index(phrase) + 1} по {text.index(phrase) + len(phrase)}" in model.calls[0]
    assert "дальнюю" not in model.calls[0] and "ClinicTest" not in model.calls[0]
    assert _submit(client, text, phrase)["ids"] == result["ids"]
    (hint,) = client.get(HINTS).json()["hints"]
    assert hint["can_add"] and hint["quote"] == quote
    assert hint["proposal"]["alias_candidate"]["code"] == "tremor" and not hint["proposal"].get("code")
    doc = session.scalar(select(Document))
    specialty = next(iter(content.codes("specialty")))
    updated = edit_document(session, doc.id, {"specialty": specialty}, agent="tester", content=content)
    session.commit()
    (after,) = client.get(HINTS).json()["hints"]
    assert after["id"] == hint["id"] and after["doc_id"] == str(updated.id)
    path = HINTS + "/" + hint["id"]
    fact_id = client.post(path, json={"decision": "add"}).raise_for_status().json()["fact_id"]
    assert client.get(BASE + "/facts").json()["assistant_pending"] == 0
    assert not session.get(Fact, UUID(fact_id)).code
    target = "/api/facts/" + fact_id + "/review"
    assert client.post(target, json={"status": "confirmed"}).status_code == 422
    client.post(target, json={"status": "confirmed", "verified_context": True}).raise_for_status()
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    (confirmed,) = client.get(BASE + "/facts").json()["facts"]
    assert confirmed["version"] == 2 and confirmed["status"] == "confirmed"
    assert not confirmed.get("code") and confirmed["alias_candidate"]["phrase"] == phrase
    assert len(model.calls) == 2


def test_context_of_other_person_not_added_even_if_model_assigns_it_to_patient(
    client, engine, session, model
):
    phrase = "Постоянно волнуется"
    text = "Пациент: У мамы бессонница. " + phrase + "."
    upload(client, text, "беседа 2025-03-05.txt")
    work(engine)
    model.response["extractions"] = [_symptom(phrase, "Тревога")]
    assert _submit(client, text, phrase)["count"] == 1
    (hint,) = client.get(HINTS).json()["hints"]
    assert not hint["can_add"] and hint["kind"] == "context" and "мамы" in hint["before"]
    assert hint["proposal"]["subject"] == "unclear"
    assert client.post(HINTS + "/" + hint["id"], json={"decision": "add"}).status_code == 409
    assert not client.get(BASE + "/facts").json()["facts"]
    source = session.scalar(select(SourceFile))
    retract_file(session, source.id, "Тест", "tester")
    session.commit()
    assert client.get(HINTS).json() == {"hints": [], "pending": 0}
    restore_file(session, source.id, "tester")
    session.commit()
    assert client.get(HINTS).json()["pending"] == 1
    client.post(HINTS + "/" + hint["id"], json={"decision": "dismiss"}).raise_for_status()
    assert _submit(client, text, phrase)["count"] == 0
    assert not client.get(BASE + "/facts").json()["facts"]
    delete_file(session, source.id, "Тест", source.file_name, "tester")
    session.commit()
    assert session.scalar(select(AssistantHint)) is None


def test_known_term_outside_selected_part_is_not_copied():
    phrase = "звон в ушах"
    text = "По утрам " + phrase + " и тревога"
    start = text.index(phrase)
    plan = FragmentPlan(
        SimpleNamespace(text=text), Window(0, 0, len(text)), start, start + len(phrase), "a", "b"
    )
    assert not plan.includes({"fact_type": "symptom", "code": "anxiety", "start": 0, "end": len(text)})
    assert plan.includes({"start": 0, "end": len(text), "term_candidate": phrase, "term_position": start})


@pytest.mark.parametrize(
    ("phrase", "quote", "scope"),
    [
        ("Пациент: Нет беспокойства.", "беспокойства", None),
        ("Беспокойства нет.", "Беспокойства нет", "affirmed"),
        ("Пациент: Я не принимаю препарат.", "принимаю препарат", None),
    ],
)
def test_unanchored_or_shortened_statement_cannot_become_positive(phrase, quote, scope):
    doc = SimpleNamespace(text=phrase, doc_date=None, data_class="synthetic", doc_type="interview_transcript")
    result = _symptom(quote, "Тревога")
    if scope is None:
        del result["symptom_attributes"]["negation_scope"]
    model = SimpleNamespace(
        data_class="synthetic", complete=lambda _: json.dumps({"extractions": [result]}, ensure_ascii=False)
    )
    assert model_candidates(doc, model) == ([], 1)


def test_single_question_never_requires_a_call(client, engine, model):
    for day, dose in ((1, 50), (2, 100)):
        upload(client, f"Принимаю сертралин {dose} мг.", f"беседа 2025-03-0{day}.txt")
    work(engine)
    ids = []
    for fact in client.get(BASE + "/facts").json()["facts"]:
        path = "/api/facts/" + fact["id"] + "/review"
        ids.append(client.post(path, json={"status": "confirmed"}).raise_for_status().json()["id"])
    body = {"task": "changes", "fact_ids": ids}
    plan = client.post(REVIEW, json=body).raise_for_status().json()
    assert not model.calls and [r["fields"]["day"] for r in plan["records"]] == [0, 1]
    (observation,) = plan["observations"]
    assert observation["title"] == "Различаются записи о дозе" and observation["records"] == ["F1", "F2"]
    assert "разные дозы" in observation["question"] and plan["option_count"] == 1
    assert plan["token"] is None and plan["route"] is None and not model.calls


@pytest.mark.parametrize("connected", [False, True])
def test_multiple_questions_keep_their_evidence_even_if_model_is_silent(
    client, engine, model, monkeypatch, connected
):
    for day, dose in ((1, 50), (2, 100), (3, 25)):
        upload(client, f"Принимаю сертралин {dose} мг.", f"беседа 2025-03-0{day}.txt")
    work(engine)
    ids = []
    for fact in client.get(BASE + "/facts").json()["facts"]:
        path = "/api/facts/" + fact["id"] + "/review"
        ids.append(client.post(path, json={"status": "confirmed"}).raise_for_status().json()["id"])
    body = {"task": "changes", "fact_ids": ids}
    if not connected:
        monkeypatch.setattr(settings, "model_provider", "disabled")
    plan = client.post(REVIEW, json=body).raise_for_status().json()
    assert not model.calls and plan["option_count"] == 3
    assert plan["observations"][0]["records"] == ["F1", "F2", "F3"]
    if connected:
        model.response = {"findings": []}
        result = (
            client.post(REVIEW, json={**body, "token": plan["token"], "confirmed": True})
            .raise_for_status()
            .json()
        )
        assert result == {"findings": [], "discarded": 0} and len(model.calls) == 1
        assert "2025-03" not in model.calls[0] and all(key not in model.calls[0] for key in ids)
    else:
        assert not plan["token"] and not plan["route"]


def test_logout_while_waiting_does_not_save_suggestion(client, engine, session, model, monkeypatch):
    phrase = "Меня беспокоит звон в ушах"
    upload(client, phrase, "беседа 2025-03-05.txt")
    work(engine)

    def on_send(self, prompt):
        session.execute(delete(LoginSession))
        session.commit()
        return json.dumps(
            {"extractions": [_symptom(phrase, "звон в ушах", new_term="звон в ушах")]}, ensure_ascii=False
        )

    monkeypatch.setattr(Gateway, "complete", on_send)
    result = _submit(client, phrase, phrase)
    assert result.get("error") and not result["ids"]
    assert session.scalar(select(AssistantHint)) is None
    assert client.get(HINTS).status_code == 401
