"""Проверка локального барьера и исходящих полей на искусственных примерах."""

import json

import pytest
from sqlalchemy import delete, select, text

from app import model_privacy
from app.config import settings
from app.model_gateway import Gateway, GatewayError
from app.model_privacy import PRIVACY_MESSAGE, require_safe_text
from app.models import (
    Account,
    Document,
    Fragment,
    GuidelineEdition,
    IngestionRun,
    LoginSession,
    Patient,
    SourceFile,
)

from . import test_facts_api, test_suggestions
from .test_facts_api import BASE, upload, work

client = test_facts_api.client
decision = test_suggestions.decision
proxy = test_suggestions.proxy


@pytest.mark.parametrize(
    "text",
    [
        "Иванов Иван Иванович",
        "Звонок Петровой",
        "Адрес: ул. Примерная, д. 4",
        "Дата рождения: 01.01.1990",
        "СНИЛС 123-456-789 01",
        "Телефон 555-12-34",
        "АСТ test@example.invalid",
        "Пациент: Я принимаю таблетки. +7 (999) 555-00-11",
        "Пациент: А.",
        "Карта № 12345",
        "беседа_clinictest_1",
        "А\u200bБ",
        "Место работы: Пример",
        "Работаю в Москве",
        "Тел. 555-12-34",
        "Номер полиса 123 123",
        "Документ 698da0c0-78ca-4aac-97dc-fcbbd339d85c",
    ],
)
def test_identifiers_block_every_field(text):
    with pytest.raises(GatewayError, match="^privacy$"):
        require_safe_text(None, "Тревога", text, patient_code="ClinicTest")


def test_clinical_terms_and_first_person_speech():
    require_safe_text(
        "Пациент: Я принимаю сертралин 50 мг.",
        "Пациентка: С утра тошнота.",
        "Калий",
        "АЛТ, АСТ",
        "Есть ли противопоказания к назначению препарата?",
        "Пациент: Нет жалоб.",
        "Врач: Назначен сертралин 50 мг.",
        "Оценить длительность симптомов и динамику состояния.",
    )


def test_patient_dictionary():
    with pytest.raises(GatewayError, match="^privacy$"):
        require_safe_text("Ответил TEST_ALIAS", aliases=["Test_Alias"])


def test_scan_failure_is_private(monkeypatch):
    def broken(*args):
        raise RuntimeError("PRIVATE")

    monkeypatch.setattr(model_privacy, "scan", broken)
    with pytest.raises(GatewayError, match="^privacy$") as caught:
        require_safe_text("Тревога")
    assert caught.value.__context__ is None


def _check_failure(response, session, kind):
    response.raise_for_status()
    assert response.json()["error"] == PRIVACY_MESSAGE
    run = session.scalars(select(IngestionRun).where(IngestionRun.kind == kind)).one()
    assert run.status == "failed" and not run.report["model_calls"]
    assert "PRIVATE" not in repr(run.report) + response.text


@pytest.mark.parametrize("comparison", [False, True])
@pytest.mark.parametrize("private", [False, True])
def test_only_relative_dates_and_checked_text(client, session, engine, monkeypatch, comparison, private):
    intro = "PRIVATE@example.invalid" if private else "Первый визит"
    upload(client, intro + ". Принимаю сертралин 50 мг.", "беседа 2025-03-01.txt")
    upload(client, "Повторный визит. Принимаю сертралин 50 мг.", "беседа 2025-03-04.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "demo")
    prompts = []

    def respond(self, prompt, **kwargs):
        prompts.append(prompt)
        if comparison:
            return json.dumps(
                {
                    "assessment": "unclear",
                    "first": "Принимаю сертралин 50 мг",
                    "second": "Принимаю сертралин 50 мг",
                }
            )
        return '{"links":[]}'

    monkeypatch.setattr(Gateway, "complete", respond)
    if comparison:
        (group,) = client.get(BASE + "/facts").json()["comparisons"]
        url, kind = "/comparisons/assist", "comparison_assist"
        body = {"group_id": group["id"], "left": 0, "right": 1}
    else:
        session.scalar(select(Document)).doc_type = "PRIVATE"
        session.commit()
        url, kind = "/context-links", "context_assist"
        body = {"fragment_ids": [str(i) for i in session.scalars(select(Fragment.id))]}
    response = client.post(BASE + url, json=body)
    if private:
        assert not prompts
        _check_failure(response, session, kind)
    else:
        response.raise_for_status()
        assert "error" not in response.json()
        (prompt,) = prompts
        assert all(word not in prompt for word in ("PRIVATE", "ClinicTest", "2025-", "беседа 2025"))
        rows = json.loads(prompt.splitlines()[-1])
        assert sorted(row["document_day" if comparison else "day"] for row in rows) == [
            0,
            3,
        ]


def test_guideline_comment_blocked_before_transport(client, proxy, session):
    edition = session.scalar(select(GuidelineEdition))
    edition.items = [{**edition.items[0], "comment": "PRIVATE@example.invalid"}]
    session.commit()
    response = client.post(test_suggestions.URL, json=proxy.body)
    assert not proxy.prompts
    _check_failure(response, session, "suggestion")


def test_source_class_mismatch_blocked_before_transport(client, proxy, session):
    session.scalar(select(SourceFile)).data_class = "personal"
    session.commit()
    response = client.post(test_suggestions.URL, json=proxy.body)
    assert response.status_code == 409 and not proxy.prompts


def test_changed_guideline_invalidates_response(client, proxy, session):
    def replace():
        edition = session.scalar(select(GuidelineEdition))
        edition.items = [{**edition.items[0], "comment": "Изменённый пункт"}]
        session.commit()

    proxy.during_call = replace
    response = client.post(test_suggestions.URL, json=proxy.body)
    response.raise_for_status()
    assert len(proxy.prompts) == 1
    assert "изменились" in response.json()["error"] and response.json()["suggestions"] == []


@pytest.mark.parametrize("change", ["logout", "disabled", "aliases", "route"])
def test_hypothesis_response_is_discarded_after_access_change(client, session, proxy, monkeypatch, change):
    def replace():
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        if change == "logout":
            session.execute(delete(LoginSession))
        elif change == "disabled":
            session.scalar(select(Account)).active = False
        elif change == "aliases":
            session.scalar(select(Patient).where(Patient.code == "ClinicTest")).aliases = ["Учебное имя"]
        else:
            monkeypatch.setattr(settings, "model_provider", "disabled")
        session.commit()

    proxy.during_call = replace
    response = client.post(test_suggestions.URL, json=proxy.body).raise_for_status().json()
    assert response.get("error") and not response["suggestions"]
    assert session.scalar(select(IngestionRun).where(IngestionRun.kind == "suggestion")).status == "failed"


@pytest.mark.parametrize("comparison", [True, False])
def test_logout_while_comparing_returns_no_quotes(client, session, engine, monkeypatch, comparison):
    for day in (1, 2):
        upload(client, f"Визит {day}. Принимаю сертралин 50 мг.", f"беседа 2025-03-0{day}.txt")
    work(engine)
    monkeypatch.setattr(settings, "litellm_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(settings, "litellm_model", "demo")

    def during_request(self, prompt, **kwargs):
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        session.execute(delete(LoginSession))
        session.commit()
        quote = "Принимаю сертралин 50 мг"
        if comparison:
            return json.dumps({"assessment": "unclear", "first": quote, "second": quote})
        return json.dumps(
            {
                "links": [
                    {
                        "kind": "reference",
                        "first": {"id": "S1", "quote": quote},
                        "second": {"id": "S2", "quote": quote},
                    }
                ]
            }
        )

    monkeypatch.setattr(Gateway, "complete", during_request)
    if comparison:
        (group,) = client.get(BASE + "/facts").json()["comparisons"]
        url = "/comparisons/assist"
        body = {"group_id": group["id"], "left": 0, "right": 1}
    else:
        url = "/context-links"
        body = {"fragment_ids": [str(key) for key in session.scalars(select(Fragment.id))]}
    response = client.post(BASE + url, json=body).raise_for_status().json()
    assert response.get("error") and not response.get("links") and "first" not in response
    assert client.get(BASE + "/facts").status_code == 401


def test_synthetic_lines_are_masked_without_changing_positions():
    original = "Карта № 123456\nТелефон 8 (900) 000-00-00\nНа осмотре пульс 78 уд/мин."
    cleaned, ranges = model_privacy.screened_synthetic_text(original,"DEMO",[])
    assert "123456" not in cleaned and "900" not in cleaned and len(ranges)==2
    assert len(original)==len(cleaned) and original.index("пульс")==cleaned.index("пульс")
    assert original.count("\n")==cleaned.count("\n")
    masked, _ = model_privacy.screened_synthetic_text("Работаю в Москве\nТревога.", "DEMO", [])
    assert "Москве" not in masked and masked.endswith("\nТревога.")
    with pytest.raises(GatewayError,match="privacy"):
        model_privacy.screened_synthetic_text("Карта № 123456","DEMO",[])
    with pytest.raises(GatewayError,match="privacy"):
        model_privacy.screened_synthetic_text("token: fake-value\nЖалобы на тревогу.","DEMO",[])
