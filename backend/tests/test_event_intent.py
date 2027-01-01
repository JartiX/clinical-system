"""Подтверждённое событие, цель пребывания и намерение различаются по контексту."""

from datetime import date

import pytest

from app.extraction.rules import extract


def events(text, kind="progress_note"):
    return [f for f in extract(text, date(2026, 3, 1), kind) if f["fact_type"] == "event"]


@pytest.mark.parametrize("line", [
    "Пройдена консультация хирурга, назначен препарат.",
    "Пройден курс психотерапии.",
    "Психотерапия завершилась.",
    "Выписался из стационара.",
    "Госпитализирована в отделение.",
    "Во время госпитализации рекомендован осмотр.",
    "Консультация эндокринолога — заключение: показатели в норме.",
    "Цель госпитализации достигнута частично.",
    "Тревога усилилась, рекомендован отдых.",
])
def test_actual_event_is_not_a_drug_prescription(line):
    (event,) = events(line)
    assert event["intent"] == "actual"


@pytest.mark.parametrize("line", [
    "Назначена консультация хирурга.",
    "Консультация была рекомендована.",
    "Запланирована госпитализация.",
    "Пациент будет госпитализирован.",
    "Планируется консультация.",
    "Направлен на повторную консультацию.",
    "На консультацию записана.",
    "Необходимо госпитализировать.",
    "План обследования: анализы, консультация специалиста.",
    "Рекомендован курс психотерапии.",
])
def test_future_action_is_not_a_visit(line):
    (event,) = events(line)
    assert event["intent"] == "prescription" and event["review_reason"] == "meaning"


@pytest.mark.parametrize("line", [
    "Пациент просил госпитализировать его.",
    "Меня интересуют сроки госпитализации.",
    "Цель госпитализации: обследование.",
    "Обеспокоен повторной госпитализацией.",
    "Обсуждалась возможность госпитализации.",
    "Пациент мог бы заняться психотерапией.",
    "Психотерапия имеет ограничения.",
    "Госпитализация была отменена.",
    "Предыдущая госпитализация была отменена.",
    "Госпитализация не планируется.",
    "Показания для госпитализации имеются.",
    "Если пациент госпитализирован, сообщить врачу.",
    "Отказался пройти консультацию.",
])
def test_discussion_is_not_evidence_of_actual_treatment(line):
    (event,) = events(line)
    assert event["intent"] == "mention" and event["review_reason"] == "meaning"


def test_condition_and_planned_action_have_independent_roles():
    condition, action = events("При обострении рекомендована консультация.")
    assert condition["intent"] == "mention" and condition["quality_issue"] == "condition"
    assert action["intent"] == "prescription"
    (ongoing,) = events("Обострение не проходило.")
    assert ongoing["intent"] == "actual" and not ongoing["negated"]
    assert ongoing["quality_issue"] == "denial"
    condition, visit = events("План обследования: при обострении консультация хирурга.")
    assert condition["quality_issue"] == "condition" and visit["intent"] == "prescription"
    context, visit = events("В период госпитализации будет назначена консультация.")
    assert context["intent"] == "mention" and visit["intent"] == "prescription"


def test_actual_past_is_not_dated_to_discharge_or_labelled_as_prescription():
    (past,) = events("Предыдущая госпитализация ■ г. Выписался с улучшением.", "discharge_summary")
    assert past["intent"] == "actual" and past["date"] is None
    (period,) = events("Госпитализация 12.02.2024 – 17.02.2024.", "discharge_summary")
    assert period["intent"] == "actual"
    assert (period["date"], period["end_date"]) == ("2024-02-12", "2024-02-17")
    (history,) = events("Предыдущая госпитализация с августа по сентябрь ■ года.")
    assert history["date"] is None and not history.get("end_date")
    (dated,) = events("Предыдущая госпитализация в августе 2022 года.")
    assert dated["date"] == "2022-08-01" and dated["precision"] == "month"


def test_date_of_visit_is_not_carried_to_a_different_event():
    event, visit = events("Госпитализация состоялась, консультация назначена на 19.03.2027.")
    assert event["intent"] == "actual" and event["date"] is None
    assert visit["intent"] == "prescription" and visit["date"] == "2027-03-19"
    (masked,) = events("Дата планируемой госпитализации: ■.")
    assert masked["intent"] == "prescription" and masked["date"] is None


def test_outcome_is_not_a_new_referral_or_a_blank_form():
    (event,) = events("Исход госпитализации: выписан.", "discharge_summary")
    assert event["intent"] == "actual" and event["review_reason"] == "meaning"
    assert not events("Исход госпитализации: выписан - 1, переведен - 2.")
    (missing,) = events("Результат госпитализации отсутствует.")
    assert missing["intent"] == "mention" and not missing["negated"]
    (combined,) = events("Госпитализация: ■, результат госпитализации: выписан.")
    assert combined["intent"] == "actual"


def test_heading_continues_after_preposition_without_dropping_the_next_episode():
    text = "Сведения о\nребенке и госпитализации: отделение. Госпитализация состоялась."
    (episode,) = events(text)
    assert episode["intent"] == "actual"
    assert text[episode["start"]:episode["end"]] == "Госпитализация состоялась"
