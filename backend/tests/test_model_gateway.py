"""Проверка маршрута и LangExtract на синтетических ответах без сетевых обращений."""

import json
import logging
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from app.config import settings
from app.extraction.model import model_candidates
from app.extraction.model_request import load_examples
from app.extraction.rules import extract
from app.model_gateway import Gateway, GatewayError, route_for


@pytest.fixture(autouse=True)
def proxy(monkeypatch):
    for prefix in ("", "local_"):
        monkeypatch.setattr(settings, prefix + "litellm_model", "demo")
        monkeypatch.setattr(settings, prefix + "litellm_key", None)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1/chat/completions")
    monkeypatch.setattr(settings, "local_litellm_url", "http://127.0.0.1:8080/v1/chat/completions")
    monkeypatch.setattr(settings, "model_max_calls", 20)
    state = SimpleNamespace(calls=[], status=200, cost="0.001", finish="stop", content='{"extractions":[]}')

    def send(client, request, **kwargs):
        assert not client.trust_env and not client.follow_redirects
        state.payload = json.loads(request.content)
        state.calls.append(str(request.url))
        if state.status is None:
            raise httpx.ReadTimeout("PRIVATE", request=request)
        choice = {"message": {"content": state.content}, "finish_reason": state.finish}
        return httpx.Response(
            state.status,
            request=request,
            json={"choices": [choice]},
            headers={
                "x-litellm-response-cost": state.cost,
                "location": "https://redirect.invalid",
            },
        )

    monkeypatch.setattr(httpx.Client, "send", send)
    return state


def test_images_only_for_public_guideline_checks(proxy, monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "openrouter")
    gateway = Gateway(route_for("guideline"), "guideline")
    for kind in ("synthetic", "deidentified", "personal"):
        with pytest.raises(GatewayError, match="blocked"):
            Gateway(route_for(kind), kind).complete("Текст", page_image=b"image")
    with pytest.raises(GatewayError, match="blocked"):
        gateway.complete("Текст", next_image=b"next")
    with pytest.raises(GatewayError, match="blocked"):
        gateway.complete("Текст", page_image=b"first", suggestions=True)
    assert not proxy.calls
    proxy.content = '{"items":[],"suggestions":[],"needs_review":false,"additions":[]}'
    assert gateway.complete("Текст", page_image=b"first", next_image=b"next") == proxy.content
    sent = proxy.payload["messages"][0]["content"]
    assert [part["type"] for part in sent] == ["text", "image_url", "image_url"]
    assert sent[1]["image_url"]["url"].endswith("Zmlyc3Q=")
    assert sent[2]["image_url"]["url"].endswith("bmV4dA==")
    assert gateway.calls[0]["class"] == "guideline"
    assert "Текст" not in str(gateway.calls)
    monkeypatch.setattr(settings, "model_provider", "local")
    with pytest.raises(GatewayError, match="blocked"):
        gateway.complete("Текст", page_image=b"first")
    assert len(proxy.calls) == 1


def _document(text, data_class="synthetic", doc_type="interview_transcript"):
    return SimpleNamespace(text=text, data_class=data_class, doc_type=doc_type, doc_date=date(2025, 6, 25))


def _candidate(kind, quote, label, author="patient", subject="patient", **attributes):
    return {
        kind: quote,
        kind + "_attributes": dict(label=label, author=author, subject=subject, **attributes),
    }


def _run(proxy, text, *extractions):
    proxy.content = json.dumps({"extractions": extractions}, ensure_ascii=False)
    doc = _document(text)
    return model_candidates(
        doc,
        Gateway(route_for("synthetic"), "synthetic"),
        extract(text, doc.doc_date, doc.doc_type),
    )


def test_class_and_route_rechecked_before_send(proxy, monkeypatch):
    data_class = "deidentified"
    external = route_for("synthetic")
    monkeypatch.setattr(settings, "model_provider", "local")
    gateway = Gateway(route_for(data_class), data_class)
    with pytest.raises(GatewayError, match="blocked"):
        model_candidates(_document("Текст", data_class), Gateway(external, "synthetic"))
    with pytest.raises(GatewayError, match="blocked"):
        Gateway(external, data_class).complete("Текст")
    for address in (
        None,
        "https://gateway.invalid/v1/chat/completions",
        "http://localhost@unsafe.invalid",
        "http://localhost:90000",
    ):
        monkeypatch.setattr(settings, "local_litellm_url", address)
        assert route_for(data_class) is None
        with pytest.raises(GatewayError, match="blocked"):
            gateway.complete("Текст")
    assert not proxy.calls
    monkeypatch.setattr(settings, "local_litellm_url", "http://127.0.0.1:8080/v1/chat/completions")
    monkeypatch.setattr(settings, "model_max_calls", 1)
    assert model_candidates(_document("Текст", data_class), gateway) == ([], 0)
    with pytest.raises(GatewayError, match="blocked"):
        gateway.complete("Текст")
    assert proxy.calls == ["http://127.0.0.1:8080/v1/chat/completions"]
    assert gateway.calls[0]["cost_usd"] == "0.001"


@pytest.mark.parametrize(
    "status,reason",
    [
        (None, "unavailable"),
        (429, "unavailable"),
        (503, "unavailable"),
        (307, "refused"),
        (403, "refused"),
    ],
)
def test_failure_redacts_provider_and_never_redirects(proxy, status, reason, monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "local")
    proxy.status = status
    proxy.content = "PRIVATE"
    gateway = Gateway(route_for("deidentified"), "deidentified")
    with pytest.raises(GatewayError, match=f"^{reason}$"):
        model_candidates(_document("PRIVATE", "deidentified"), gateway)
    assert proxy.calls == ["http://127.0.0.1:8080/v1/chat/completions"]
    assert gateway.calls[0]["status"] == "failed"
    assert "PRIVATE" not in repr(gateway.calls)


@pytest.mark.parametrize(
    "content,finish",
    [
        ('{"extractions":[]}', "length"),
        ('{"extractions":[],"extractions":[]}', "stop"),
        ('{"extractions":[{}]}', "stop"),
        ('{"extractions":[{"symptom":"PRIVATE"}]}', "stop"),
        ("PRIVATE", "stop"),
        (None, "stop"),
    ],
)
def test_invalid_response_is_not_empty_success(proxy, content, finish):
    proxy.content, proxy.finish = content, finish
    gateway = Gateway(route_for("synthetic"), "synthetic")
    with pytest.raises(GatewayError, match="^invalid_response$"):
        model_candidates(_document("PRIVATE"), gateway)
    assert gateway.calls[0]["status"] == "failed"


def test_log_has_no_prompt_content_or_untrusted_cost(proxy, caplog):
    proxy.cost = "PRIVATE"
    proxy.content = json.dumps({"extractions": [_candidate("symptom", "PRIVATE", "Тремор")]})
    gateway = Gateway(route_for("synthetic"), "synthetic")
    with caplog.at_level(logging.DEBUG):
        model_candidates(_document("PRIVATE"), gateway)
    assert "PRIVATE" not in caplog.text
    assert "PRIVATE" not in repr(gateway.calls)
    assert gateway.calls[0]["cost_usd"] is None


def test_annotated_examples_keep_exact_evidence(proxy):
    for example in load_examples():
        (hit,) = example.extractions
        proposal = _candidate(hit.extraction_class, hit.extraction_text, **hit.attributes)
        items, discarded = _run(proxy, example.text, proposal)
        if hit.attributes["subject"] == "other":
            assert not items and discarded == 1
            continue
        assert not discarded, example.text
        (item,) = items
        assert item["label"] == hit.attributes["label"]
        assert example.text[item["start"] : item["end"]] == hit.extraction_text


def test_do_not_guess_person_or_turn_question_into_answer(proxy):
    candidate = _candidate("symptom", "плохо спите", "Бессонница", author="clinician")
    assert _run(proxy, "Врач: Вы плохо спите?", candidate) == ([], 1)
    item = _candidate("symptom", "Плохо сплю", "Бессонница")
    del item["symptom_attributes"]["subject"]
    assert _run(proxy, "Плохо сплю", item) == ([], 1)


def test_mother_speaks_about_herself_then_the_patient(proxy):
    text = "Мать: Я принимаю дулоксетин 60 мг, а пациент сертралин не принимает."
    items, discarded = _run(
        proxy,
        text,
        _candidate(
            "medication",
            "Я принимаю дулоксетин 60 мг",
            "Дулоксетин",
            "informant",
            action="taking",
            intent="actual",
            dose="60 мг",
        ),
        _candidate(
            "medication",
            "пациент сертралин не принимает",
            "Сертралин",
            "informant",
            action="not_taking",
            intent="actual",
            negated=True,
        ),
    )
    assert discarded == 1
    assert [(item["label"], item["negated"]) for item in items] == [("Сертралин", True)]


def test_unseen_paraphrase_and_dated_measurement_among_local_facts(proxy):
    text = "Тремор. Плохо сплю. СРБ по лабораторному бланку от 18.06.2025 — 3,50 мг/л."
    assert [item["label"] for item in extract(text, None, "interview_transcript")] == ["Тремор"]
    items, discarded = _run(
        proxy,
        text,
        _candidate("symptom", "Плохо сплю", "Бессонница"),
        _candidate(
            "measurement",
            text.split("сплю. ")[1],
            "С-реактивный белок",
            amount=3.5,
            unit="мг/л",
            date="2025-06-18",
        ),
        _candidate("symptom", "Несуществующая цитата", "Тревога"),
    )
    assert discarded == 1
    assert [item["label"] for item in items] == ["Бессонница", "С-реактивный белок"]
    assert items[1]["date_origin"] == "text"


@pytest.mark.parametrize(
    "text,kind,quote,label,attrs",
    [
        ("Тремор. Тремор.", "symptom", "Тремор", "Тремор", {}),
        ("Тремор", "symptom", "Тремор", "Бессонница", {}),
        ("Тремор", "symptom", "Тремор", "Тремор", {"date": "2025-06-25"}),
        ("Тремор", "symptom", "Тремор", "Тремор", {"unit": "кг"}),
        ("Тремор", "symptom", "Тремор", "Тремор", {"code": "insomnia"}),
        (
            "Тремор в мае 2025",
            "symptom",
            "Тремор в мае 2025",
            "Тремор",
            {"date": "2025-05-01"},
        ),
        ("Тремор вчера", "symptom", "Тремор вчера", "Тремор", {"date": "2025-06-23"}),
        ("Тремора нет", "symptom", "Тремора", "Тремор", {}),
        ("Возможно, тремор", "symptom", "тремор", "Тремор", {}),
        (
            "У матери бронхиальная астма",
            "diagnosis",
            "бронхиальная астма",
            "Бронхиальная астма",
            {},
        ),
        ("У матери плохо со сном", "symptom", "плохо со сном", "Бессонница", {}),
        ("Врач: плохо со сном", "symptom", "плохо со сном", "Бессонница", {}),
        ("Сертралин", "medication", "Сертралин", "Сертралин", {"action": "taking"}),
        (
            "Сертралин 50 мг",
            "medication",
            "Сертралин 50 мг",
            "Сертралин",
            {"action": "taking", "dose": "50 мг"},
        ),
        ("Вес снизился на 5 кг", "measurement", "Вес снизился на 5 кг", "Вес", {"amount": 5, "unit": "кг"}),
        ("Сертралин", "symptom", "Сертралин", "Тремор", {}),
        (
            "Вес 80 кг, рост 170 см",
            "measurement",
            "Вес 80 кг, рост 170 см",
            "Вес",
            {"amount": 170},
        ),
        ("Вес 80 кг", "measurement", "Вес 80 кг", "Вес", {"amount": 80, "unit": "г"}),
        ("Вес 80 кг", "measurement", "Вес 80 кг", "Вес", {"amount": 8}),
        ("Вес 1 кг", "measurement", "Вес 1 кг", "Вес", {"amount": True}),
        (
            "Вес от 01.05.2025",
            "measurement",
            "Вес от 01.05.2025",
            "Вес",
            {"amount": 2025},
        ),
        (
            "СРБ <5 мг/л",
            "measurement",
            "СРБ <5 мг/л",
            "С-реактивный белок",
            {"amount": 5},
        ),
        (
            "Сертралин 150 мг",
            "medication",
            "Сертралин 150 мг",
            "Сертралин",
            {"dose": "50 мг"},
        ),
        (
            "Сертралин 150 мг",
            "medication",
            "Сертралин 150 мг",
            "Дулоксетин",
            {"dose": "150 мг"},
        ),
        (
            "Назначен сертралин",
            "medication",
            "Назначен сертралин",
            "Сертралин",
            {"action": "taking"},
        ),
        (
            "Принимаю сертралин",
            "medication",
            "Принимаю сертралин",
            "Сертралин",
            {"action": "taking", "reason": "из-за боли"},
        ),
    ],
)
def test_reject_unsupported_attributes_and_ambiguous_evidence(proxy, text, kind, quote, label, attrs):
    assert _run(proxy, text, _candidate(kind, quote, label, **attrs)) == ([], 1)


@pytest.mark.parametrize("provider", ["openrouter", "local", "disabled"])
def test_personal_originals_never_reach_a_model(proxy, monkeypatch, provider):
    monkeypatch.setattr(settings, "model_provider", provider)
    assert route_for("personal") is None
    for route in (None, route_for("synthetic"), route_for("deidentified")):
        with pytest.raises(GatewayError, match="blocked"):
            Gateway(route, "personal").complete("Тест")
    assert not proxy.calls
