"""Проверки предложений вне справочника, границ текста и остановки шлюза."""

import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.extraction.model import model_candidates
from app.extraction.rules import extract
from app.extraction.windows import windows
from app.model_gateway import Gateway, GatewayError
from app.models import Document, IngestionRun, Patient

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
URL = BASE + "/facts"


def _item(kind, quote, literal, **attrs):
    return {
        kind: quote,
        kind + "_attributes": {
            "label": literal,
            "new_term": literal,
            "negated": False,
            "negation_scope": "denied" if attrs.get("negated") else "affirmed",
            "subject": "patient",
            "author": "patient",
            **attrs,
        },
    }


def _read(text, *items):
    doc = SimpleNamespace(text=text, data_class="synthetic", doc_type="interview_transcript", doc_date=None)
    gateway = SimpleNamespace(
        data_class="synthetic", complete=lambda prompt: json.dumps({"extractions": items}, ensure_ascii=False)
    )
    return model_candidates(doc, gateway)


@pytest.mark.parametrize(
    ("kind", "quote", "word", "attrs"),
    [
        ("symptom", "По утрам шум в голове", "шум в голове", {}),
        ("symptom", "Звона в ушах нет", "Звона в ушах", {"negated": True}),
        ("event", "Произошла смена работы", "смена работы", {}),
        ("medication", "Я принимаю тестолин 25 мг", "тестолин", {"action": "taking", "dose": "25 мг"}),
        ("measurement", "Демопоказатель 12,5 ммоль/л", "Демопоказатель", {"amount": 12.5, "unit": "ммоль/л"}),
    ],
)
def test_literal_without_catalog_code(kind, quote, word, attrs):
    text = "Пациент: " + quote + "."
    assert not extract(text, None, "interview_transcript")
    (item,), discarded = _read(text, _item(kind, quote, word, **attrs))
    assert discarded == 0 and item["review_reason"] == "meaning" and item["code"] is None
    assert item["term_candidate"] == word and item["term_position"] == text.index(word)
    assert text[item["start"] : item["end"]] == quote
    for key, value in attrs.items():
        assert item[key] == value


@pytest.mark.parametrize(
    ("kind", "quote", "word", "attrs"),
    [
        ("diagnosis", "Ночью слышу гул", "Ночью слышу гул", {}),
        ("diagnosis", "Выписка содержит код", "код", {"code": "F41.1"}),
        ("medication", "Обсудили тестолин", "тестолин", {"action": "prescribed", "intent": "prescription"}),
        ("medication", "Я принимаю тестолин 150 мг", "тестолин", {"action": "taking", "dose": "50 мг"}),
        ("medication", "Я купил тестолин", "тестолин", {"action": "taking"}),
        ("medication", "Пью тестолин", "тестолин", {"code": "N06AB06"}),
        ("measurement", "Демопоказатель 15 мг/л", "Демопоказатель", {"amount": 5, "unit": "мг/л"}),
        ("measurement", "Демопоказатель 15 мг/л", "Демопоказатель", {"amount": 15, "unit": "мг"}),
        ("measurement", "Демопоказатель <15 мг/л", "Демопоказатель", {"amount": 15, "unit": "мг/л"}),
        ("measurement", "Демопоказатель 15", "Демопоказатель", {"amount": 15, "unit": "мг/л"}),
        ("symptom", "У попутчика звон в ушах", "звон в ушах", {}),
        ("symptom", "Беспокоит звон в ушах", "звон в ушах", {"label": "Другой термин"}),
        ("symptom", "Звона в ушах нет", "Звона в ушах", {"negation_scope": "denied", "negated": False}),
        (
            "symptom",
            "Я не жалуюсь на звон в ушах",
            "звон в ушах",
            {"negation_scope": "denied", "negated": False},
        ),
        (
            "symptom",
            "Я никогда не слышу звон в ушах",
            "звон в ушах",
            {"negation_scope": "denied", "negated": False},
        ),
        ("medication", "Тестолин 15 мг не назначали", "Тестолин", {"action": "prescribed", "dose": "15 мг"}),
        ("measurement", "Демопоказатель 15 мг^2", "Демопоказатель", {"amount": 15, "unit": "мг"}),
        ("symptom", "Я плохо сплю", "озноб", {}),
        ("symptom", "Звон в ушах?", "Звон в ушах", {}),
        ("symptom", "Тремор", "Тремор", {}),
        ("event", "Врач сказал прийти на осмотр", "осмотр", {"intent": "prescription"}),
    ],
)
def test_no_unsupported_new_facts(kind, quote, word, attrs):
    assert _read(quote, _item(kind, quote, word, **attrs)) == ([], 1)


def test_personal_header_is_blocked_before_interpretation(monkeypatch):
    quote = "Адрес неизвестен"
    monkeypatch.setattr("app.extraction.model.request_extractions", lambda *_, **kw: pytest.fail("Запрос запрещён"))
    with pytest.raises(GatewayError, match="privacy"):
        _read(quote, _item("symptom", quote, quote))


def test_no_omitted_negation_or_hypothetical_diagnosis():
    quote = "звон в ушах"
    assert _read("Отрицаю звон в ушах", _item("symptom", quote, quote)) == ([], 1)
    assert _read(
        "Периодически звон в ушах",
        {
            "diagnosis": "Периодически звон в ушах",
            "diagnosis_attributes": {
                "subject": "patient",
                "author": "patient",
                "label": "Бронхиальная астма",
            },
        },
    ) == ([], 1)


def _long_text():
    intro = "Пациент: Беспокоит звон в ушах.\n"
    q = "Врач: Дулоксетин 60 мг принимаете?"
    reply = "Да, по тридцать миллиграммов вечером"
    line = "Служебное предложение без описания состояния. "
    padding = (line * 140)[: 4990 - len(q) - len(intro)]
    text = intro + padding + "\n" + q + "\nПациент: " + reply + "."
    return text, q, reply


def test_window_has_context_absolute_offsets_and_no_overlap_duplicates():
    text, q, reply = _long_text()
    first, second = windows(text)
    assert text[first.end :].startswith("Пациент: Да") and second.start < first.end - 800
    assert text[second.start : second.end].endswith(q + "\nПациент: " + reply + ".")
    assert not second.contains(first.end - 20, first.end)
    assert list(windows(text, first.end)) == [second]
    for source in ["слово" * 19000, "", "💡 Первый абзац.\r\n" * 713]:
        parts = list(windows(source))
        assert "".join(source[p.cursor : p.end] for p in parts) == source
        assert all(p.end - p.start <= 5000 and p.cursor < p.end for p in parts)


def _configure(monkeypatch):
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "test")


def test_budget_continues_after_last_success_in_one_document(client, engine, monkeypatch):
    text, q, reply = _long_text()
    upload(client, text, "беседа 2026-02-16.txt")
    work(engine)
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "model_max_calls", 1)
    first, second = windows(text)
    calls = []

    def respond(self, prompt):
        self.calls.append({"status": "ok"})
        calls.append(prompt)
        if len(calls) == 1:
            assert q in prompt and reply not in prompt
            item = _item("symptom", "Беспокоит звон в ушах", "звон в ушах")
        else:
            assert q in prompt and reply in prompt
            item = {
                "medication": q + "\nПациент: " + reply,
                "medication_attributes": {
                    "subject": "patient",
                    "author": "patient",
                    "label": "Дулоксетин",
                    "assertion": reply,
                    "action": "taking",
                    "intent": "actual",
                    "frequency": "вечером",
                    "dose": "тридцать миллиграммов",
                },
            }
        return json.dumps({"extractions": [item]}, ensure_ascii=False)

    monkeypatch.setattr(Gateway, "complete", respond)
    plan = client.get(URL).json()["model_plan"]
    assert len(plan) == 1 and plan[0]["parts"] == 2
    client.post(
        BASE + "/extract", json={"use_model": True, "document_ids": [plan[0]["id"]]}
    ).raise_for_status()
    work(engine)
    view = client.get(URL).json()
    assert view["model_failed"] == 0 and len(calls) == 1
    assert view["queued"] and view["model_progress"] == {"processed": 1, "total": 2}
    assert view["model_plan"][0]["processed"] == first.end
    (novel,) = view["facts"]
    assert not novel["batch_eligible"] and novel["id"] not in client.get(BASE + "/export.ttl").text
    work(engine)
    view = client.get(URL).json()
    assert not view["failed"] and not view["queued"] and view["model_plan"][0]["processed"] == 0
    assert view["last_run"]["report"]["model_parts"] == 2
    assert len(calls) == 2 and len(view["facts"]) == 2 and not view["courses"]
    assert novel in view["facts"]
    medication = next(f for f in view["facts"] if f["fact_type"] == "medication")
    assert medication["dose"] == "30 мг"
    assert [s["start"] for s in medication["sources"]] == [text.index(q), second.cursor]
    assert all(text[s["start"] : s["end"]] == s["quote"] for s in medication["sources"])


def test_selected_documents_only_and_reject_outdated_selection(client, engine, monkeypatch):
    upload(client, "Первое сообщение для сверки.", "беседа 2026-01-21.txt")
    upload(client, "Скрытый материал из второго источника.", "беседа 2026-01-22.txt")
    work(engine)
    _configure(monkeypatch)
    plan = client.get(URL).json()["model_plan"]
    calls = []

    def respond(self, prompt):
        calls.append(prompt)
        return '{"extractions":[]}'

    monkeypatch.setattr(Gateway, "complete", respond)
    for ids in [[], [str(uuid4())], [plan[0]["id"], str(uuid4())]]:
        assert (
            client.post(BASE + "/extract", json={"use_model": True, "document_ids": ids}).status_code == 422
        )
    client.post(
        BASE + "/extract", json={"use_model": True, "document_ids": [plan[0]["id"]]}
    ).raise_for_status()
    work(engine)
    assert len(calls) == 1 and "Первое сообщение" in calls[0] and "Скрытый материал" not in calls[0]


def test_cross_document_selection_returns_grounded_pairs_only(client, engine, monkeypatch, session):
    left, right = "Назначен сертралин 50 мг.", "Я принимаю сертралин 25 мг."
    upload(client, left, "консультация 2025-01-11.txt")
    upload(client, right, "беседа 2025-01-12.txt")
    upload(client, "Непередаваемая реплика.", "беседа 2025-01-13.txt")
    upload(client, "Другой пациент.", "беседа 2025-01-11.txt", code="Different")
    work(engine)
    _configure(monkeypatch)
    ids = [d["id"] for d in client.get(BASE + "/documents").json()]
    fragments = [client.get("/api/documents/" + i).json()["fragments"][0]["id"] for i in ids]
    other = client.get("/api/patients/Different/documents").json()[0]["id"]
    foreign = client.get("/api/documents/" + other).json()["fragments"][0]["id"]
    url = BASE + "/context-links"
    before = client.get(URL).json()["facts"]
    calls = []

    def respond(self, prompt, **kwargs):
        calls.append(prompt)
        assert kwargs["links"] and "Непередаваемая реплика" not in prompt and "Другой пациент" not in prompt
        assert not any(i in prompt for i in fragments)
        pair = {
            "kind": "plan_actual",
            "first": {"id": "S1", "quote": left},
            "second": {"id": "S2", "quote": right},
        }
        return json.dumps(
            {
                "links": [
                    pair,
                    pair,
                    {**pair, "kind": "diagnosis"},
                    {**pair, "second": {"id": "S2", "quote": "придумано"}},
                ]
            }
        )

    monkeypatch.setattr(Gateway, "complete", respond)
    for invalid in [[foreign, fragments[1]], fragments[:1] * 2]:
        assert client.post(url, json={"fragment_ids": invalid}).status_code == 409
    assert not calls
    response = client.post(url, json={"fragment_ids": fragments[:2]}).json()
    assert len(response["links"]) == 1 and response["discarded"] == 3
    assert response["links"][0]["first"]["doc_id"] == ids[0]
    assert response["links"][0]["second"]["quote"] == right
    assert before == client.get(URL).json()["facts"]
    run = session.scalar(select(IngestionRun).where(IngestionRun.kind == "context_assist"))
    assert left not in str(run.report) and right not in str(run.report)
    assert session.scalar(select(Patient).where(Patient.code == "ClinicTest")) is not None


def test_new_symptom_does_not_replace_a_known_one():
    quote = "У меня тревога и шум в ушах"
    items, discarded = _read(quote, _item("symptom", quote, "шум в ушах"))
    assert not discarded and [f["label"] for f in items] == ["шум в ушах"]


def test_context_links_reject_missing_negation_or_trailing_condition():
    from app.api.context_links import _links

    for full, short in [
        ("Я не принимаю тестолин.", "принимаю тестолин"),
        ("Принимаю тестолин только при ухудшении.", "Принимаю тестолин"),
    ]:
        snapshot = {
            "S1": {"text": full, "start": 5, "fragment_id": "a", "doc_id": "1"},
            "S2": {"text": "Приём отменён.", "start": 1, "fragment_id": "b", "doc_id": "2"},
        }
        link = {
            "kind": "discrepancy",
            "first": {"id": "S1", "quote": short},
            "second": {"id": "S2", "quote": "Приём отменён."},
        }
        assert _links(json.dumps({"links": [link]}), snapshot) == {"links": [], "discarded": 1}


def test_budget_does_not_mix_catalog_versions(client, engine, monkeypatch):
    from app.extraction import pipeline

    text, _, _ = _long_text()
    upload(client, text, "беседа 2026-03-16.txt")
    work(engine)
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "model_max_calls", 1)
    count = []

    def respond(self, prompt):
        count.append(prompt)
        self.calls.append({"status": "ok"})
        return '{"extractions":[]}'

    monkeypatch.setattr(Gateway, "complete", respond)
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    monkeypatch.setattr(pipeline, "relevant_revision", lambda *_: "new")
    client.post(BASE + "/extract", json={"use_model": True, "retry_only": True}).raise_for_status()
    work(engine)
    result = client.get(URL).json()
    assert result["last_run"]["report"]["failed_documents"][0]["reason"] == "catalog_changed"
    assert len(count) == 1 and result["model_failed"] == 1
    monkeypatch.setattr(settings, "model_max_calls", 3)
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    assert len(count) == 3 and not client.get(URL).json()["failed"]


def test_overlap_never_counts_two_copies():
    quote = "Беспокоит звон в ушах"
    item = _item("symptom", quote, "звон в ушах")
    text = "А" * 4380 + "\n" + quote + ".\n" + "Б" * 2000
    assert len(list(windows(text))) == 2
    (fact,), discarded = _read(text, item)
    assert not discarded and fact["start"] == text.index(quote)


def test_replaced_source_invalidates_link_response(client, engine, monkeypatch):
    _configure(monkeypatch)
    upload(client, "Беспокоит звон в ушах.\nДругой фрагмент для проверки.", "беседа 2026-01-21.txt")
    work(engine)
    doc = client.get(BASE + "/documents").json()[0]["id"]
    fragments = client.get("/api/documents/" + doc).json()["fragments"]

    def replace(self, prompt, **kwargs):
        with Session(engine) as db, db.begin():
            db.get(Document, UUID(doc)).is_current = False
        return '{"links":[]}'

    monkeypatch.setattr(Gateway, "complete", replace)
    response = client.post(BASE + "/context-links", json={"fragment_ids": [f["id"] for f in fragments]})
    assert response.status_code == 200 and "изменились" in response.json()["error"]
    assert response.json()["links"] == []


def test_removing_a_model_response_does_not_remove_a_new_term(client, engine, monkeypatch):
    _configure(monkeypatch)
    quote = "Иногда появляется шум в ушах"
    upload(client, quote, "беседа 2026-01-21.txt")
    work(engine)
    answer = {"extractions": [_item("symptom", quote, "шум в ушах")]}
    monkeypatch.setattr(Gateway, "complete", lambda *_: json.dumps(answer, ensure_ascii=False))
    for version, issue in [(1, None), (2, "not_repeated"), (2, "not_repeated")]:
        client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
        work(engine)
        (item,) = client.get(URL).json()["facts"]
        assert item["version"] == version and item["status"] == "unconfirmed"
        assert item.get("quality_issue") == issue
        assert item["term_candidate"] == "шум в ушах" and item["sources"][0]["quote"] == quote
        answer["extractions"] = []
    assert not client.get(URL + "?verified_only=true").json()["facts"]
    client.post("/api/facts/" + item["id"] + "/review", json={"status": "rejected"}).raise_for_status()
    client.post(BASE + "/extract", json={}).raise_for_status()
    work(engine)
    (rejected,) = client.get(URL).json()["facts"]
    assert rejected["status"] == "rejected"


@pytest.mark.parametrize(
    ("text", "scope", "denied"),
    [
        ("Не каждый день меня беспокоит шум в ушах", "other", False),
        ("Я не жалуюсь на шум в ушах", "denied", True),
        ("На шум в ушах не жалуюсь", "denied", True),
        ("Шум в ушах бывает не всегда", "other", False),
        ("Не могу заснуть, мешает шум в ушах", "affirmed", False),
    ],
)
def test_model_identifies_what_is_negated_without_parsing_russian(text, scope, denied):
    (f,), discarded = _read(text, _item("symptom", text, "шум в ушах", negated=denied, negation_scope=scope))
    assert discarded == 0 and f["negated"] == denied and f["review_reason"] == "meaning"
    assert f["negation_scope"] == scope


def test_model_can_challenge_a_local_assertion_but_not_silently_change_it(client, engine, monkeypatch):
    _configure(monkeypatch)
    text = "Я не жалуюсь на тремор"
    upload(client, text + ".", "беседа 2026-03-19.txt")
    work(engine)
    (before,) = client.get(URL).json()["facts"]
    assert before["negated"] is False
    attrs = {
        "label": "Тремор",
        "subject": "patient",
        "author": "patient",
        "negated": True,
        "negation_scope": "denied",
    }
    answer = {"extractions": [{"symptom": text, "symptom_attributes": attrs}]}
    monkeypatch.setattr(Gateway, "complete", lambda *_: json.dumps(answer, ensure_ascii=False))
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    (f,) = client.get(URL).json()["facts"]
    assert f["negated"] is False and f["model_suggestion"] == {"negated": True}
    assert f["review_reason"] == "meaning" and not f["batch_eligible"]
    assert f["sources"][0]["quote"] == text
    path = "/api/facts/" + f["id"] + "/review"
    body = {"status": "corrected", "changes": f["model_suggestion"]}
    assert client.post(path, json=body).status_code == 422
    client.post(path, json={**body, "verified_context": True}).raise_for_status()
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    (result,) = client.get(URL).json()["facts"]
    assert result["status"] == "corrected" and result["negated"] and not result.get("model_suggestion")


def test_frequency_is_not_denial_of_taking():
    text = "Я принимаю сертралин не каждый день"
    attrs = {
        "author": "patient",
        "subject": "patient",
        "label": "Сертралин",
        "action": "taking",
        "negated": False,
        "negation_scope": "frequency",
        "frequency": "не каждый день",
    }
    (result,), discarded = _read(text, {"medication": text, "medication_attributes": attrs})
    assert not discarded and result["frequency"] == "не каждый день" and not result["negated"]
    assert _read(
        text, {"medication": text, "medication_attributes": {**attrs, "frequency": "ежедневно"}}
    ) == ([], 1)


def test_symptom_frequency_from_full_sentence():
    text = "Шум в голове возникает не каждую неделю"
    for scope in ("frequency", "other"):
        (result,), discarded = _read(
            text, _item("symptom", text, "Шум в голове", frequency="не каждую неделю", negation_scope=scope)
        )
        assert not discarded and result["frequency"] == "не каждую неделю" and not result["negated"]
        assert result["review_reason"] == "meaning"
    assert _read(
        text, _item("symptom", text, "Шум в голове", frequency="ежедневно", negation_scope="frequency")
    ) == ([], 1)


def test_unlisted_action_with_explicit_evidence_is_an_edit_not_a_second_course():
    from app.extraction.proposals import merge_proposals

    quote = "Сертралин я глотаю перед завтраком"
    attrs = {
        "label": "Сертралин",
        "action": "taking",
        "intent": "actual",
        "negated": False,
        "negation_scope": "affirmed",
        "author": "patient",
        "subject": "patient",
        "action_evidence": "я глотаю",
        "frequency": "перед завтраком",
    }
    local = extract(quote, None, "interview_transcript")
    assert len(local) == 1 and local[0]["action"] == "mention"
    proposals, rejected = _read(quote, {"medication": quote, "medication_attributes": attrs})
    assert not rejected
    merge_proposals(local, proposals)
    assert len(local) == 1 and local[0]["action"] == "mention" and local[0]["review_reason"] == "meaning"
    assert local[0]["model_suggestion"]["action"] == "taking"
    assert _read(
        quote, {"medication": quote, "medication_attributes": {**attrs, "action_evidence": "пью"}}
    ) == ([], 1)


def test_model_cannot_cut_a_phrase_even_when_it_reports_no_negation():
    text = "Я не жалуюсь на плохой сон"
    candidate = {
        "symptom": "плохой сон",
        "symptom_attributes": {
            "label": "Бессонница",
            "author": "patient",
            "subject": "patient",
            "negation_scope": "affirmed",
            "negated": False,
        },
    }
    assert _read(text, candidate) == ([], 1)


def test_automatic_batches_keep_selection_and_one_job(client, engine, monkeypatch):
    for i in range(5):
        upload(client, f"Синтетическое наблюдение номер {i}.", f"беседа 2026-03-0{i+1}.txt")
    work(engine)
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "model_max_calls", 2)
    seen = []

    def respond(self, prompt):
        self.calls.append({"status": "ok"})
        seen.append(prompt)
        return '{"extractions":[]}'

    monkeypatch.setattr(Gateway, "complete", respond)
    plan = client.get(URL).json()["model_plan"]
    body = {"use_model": True, "document_ids": [d["id"] for d in plan]}
    job = client.post(BASE + "/extract", json=body).json()["job_id"]
    for count in (2, 4):
        work(engine)
        view = client.get(URL).json()
        assert view["queued"] and not view["model_failed"]
        assert view["model_progress"] == {"processed": count, "total": 5}
        assert client.post(BASE + "/extract", json=body).json()["job_id"] == job
    upload(client, "Новый документ вне выбора.", "беседа 2026-03-06.txt")
    work(engine)
    assert len(seen) == 5 and not any("Новый документ вне выбора" in text for text in seen)
    with Session(engine) as db:
        completed = db.get(IngestionRun, UUID(job))
        assert completed.status == "done"
        assert completed.report["model_parts"] == len(completed.report["model_calls"]) == 5
        assert completed.report["failed_documents"] == []


def test_changed_provider_stops_automatic_continuation(client, engine, monkeypatch):
    upload(client, _long_text()[0])
    work(engine)
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "model_max_calls", 1)

    def respond(self, prompt):
        self.calls.append({"status": "ok"})
        return '{"extractions":[]}'

    monkeypatch.setattr(Gateway, "complete", respond)
    client.post(BASE + "/extract", json={"use_model": True}).raise_for_status()
    work(engine)
    monkeypatch.setattr(settings, "litellm_model", "other")
    work(engine)
    view = client.get(URL).json()
    assert not view["queued"] and view["model_failed"] == 1
    assert view["last_run"]["report"]["reason"] == "route_changed"


def test_invalid_long_reply_is_split_without_duplicate_or_lost_span(monkeypatch):
    intro = "Вводное предложение. " * 92
    quote = "Беспокоит звон в ушах"
    tail = "Ещё одно предложение. " * 100
    text = intro + quote + ". " + tail
    doc = SimpleNamespace(text=text, doc_type="interview_transcript", doc_date=None, data_class="synthetic")
    calls = []

    def respond(prompt):
        calls.append({"status":"ok"})
        if len(calls)==1:
            calls[-1]["status"]="failed"
            raise GatewayError("invalid_response")
        rows=[_item("symptom",quote,"звон в ушах")] if quote in prompt else []
        return json.dumps({"extractions":rows},ensure_ascii=False)

    gateway = SimpleNamespace(data_class="synthetic",complete=respond,calls=calls)
    monkeypatch.setattr(settings, "model_max_calls", 5)
    (item,), discarded = model_candidates(doc, gateway)
    assert not discarded and len(calls)==3 and calls[0]["subdivided"]
    assert item["start"]==len(intro) and text[item["start"]:item["end"]]==quote


def test_invalid_long_reply_stops_on_small_parts_and_privacy_is_not_retried(monkeypatch):
    from app.extraction.model import InterruptedExtraction

    doc = SimpleNamespace(text="Текст. "*600, doc_type="interview_transcript", doc_date=None, data_class="synthetic")
    for reason in ("invalid_response","privacy","unavailable"):
        calls = []
        def respond(prompt, error=reason, log=calls):
            log.append({"status":"failed"})
            raise GatewayError(error)
        gateway = SimpleNamespace(data_class="synthetic",complete=respond,calls=calls)
        monkeypatch.setattr(settings, "model_max_calls", 20)
        with pytest.raises(InterruptedExtraction,match=reason) as exc:
            model_candidates(doc, gateway)
        assert exc.value.cursor==0
        if reason=="invalid_response":
            assert 2<=len(calls)<=5
        else:
            assert len(calls)==1


def test_shorter_failed_window_keeps_adjacent_context_and_moves_forward():
    from app.extraction.windows import Window, subdivide

    text = "Заголовок. " * 300
    original = Window(0, 1150, 2320)
    first, second = subdivide(text, original)
    assert 0 < first.start < first.cursor == original.cursor
    assert first.end == second.cursor and first.start < second.start < first.end
    assert first.cursor < first.end < second.end == original.end
    assert second.end - second.start < original.end - original.start
    assert subdivide(text, Window(0, 0, 500)) is None


def test_invalid_last_call_resumes_only_after_progress(monkeypatch):
    from app.extraction.model import InterruptedExtraction
    from app.extraction.windows import windows

    text = "Заголовок. " * 750
    doc = SimpleNamespace(text=text, doc_type="progress_note", doc_date=None, data_class="synthetic")
    calls = []

    def respond(*args, **kwargs):
        calls.append({})
        if len(calls) == 1:
            return []
        raise GatewayError("invalid_response")

    monkeypatch.setattr("app.extraction.model.request_extractions", respond)
    monkeypatch.setattr(settings, "model_max_calls", 2)
    monkeypatch.setattr(settings, "model_review", False)
    gateway = SimpleNamespace(calls=calls, data_class="synthetic")
    with pytest.raises(InterruptedExtraction, match="limit") as error:
        model_candidates(doc, gateway, [])
    assert error.value.cursor == next(windows(text)).end
    doc.model_cursor = error.value.cursor
    calls.clear()
    monkeypatch.setattr("app.extraction.model.request_extractions", lambda *a, **k: respond())
    calls.append({})
    with pytest.raises(InterruptedExtraction, match="invalid_response") as error:
        model_candidates(doc, gateway, [])
    assert error.value.cursor == doc.model_cursor
