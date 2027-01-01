"""Проверки извлечения фактов на независимых синтетических фразах."""

from datetime import date

import pytest

from app.extraction.measurement_values import derive_bmi
from app.extraction.rules import extract
from app.extraction.term_matching import normalize_candidate
from app.facts.courses import summarize

REFERENCE = date(2025, 6, 18)


@pytest.mark.parametrize("text", ["Дрожи в руках не ощущаю", "Не чувствую усталости", "Сердцебиения не замечал"])
def test_reported_absence(text):
    (fact,) = extract(text, REFERENCE, "interview_transcript")
    assert fact["negated"] and fact["author"] == "patient"


@pytest.mark.parametrize("text", ["Сертралин не назначался", "Не рекомендован сертралин 50 мг"])
def test_absent_prescription_never_creates_course(text):
    (fact,) = _medications(text)
    assert fact["negated"]
    assert not summarize([fact])["courses"]


def test_prescription_and_actual_dose_in_one_sentence():
    items = _record("Назначен сертралин 50 мг, принимает 25 мг.", "visit", "2025-01-01")
    assert [(item["intent"], item["dose"]) for item in items] == [
        ("prescription", "50 мг"),
        ("actual", "25 мг"),
    ]
    assert len(summarize(items)["conflicts"]) == 1


def test_conflict_requires_an_active_prescription():
    items = _record("Назначен сертралин 50 мг на 7 дней.", "visit", "2025-01-01")
    items += _record("Принимаю сертралин 25 мг.", "words", "2025-02-01", "interview_transcript")
    assert not summarize(items)["conflicts"]
    assert summarize(items)["courses"][0]["end"] == "2025-01-07"


def test_negation_stops_at_new_predicate():
    items = extract("Отрицает тревогу, бессонница сохраняется.", REFERENCE, "progress_note")
    assert [(item["code"], item["negated"]) for item in items] == [("anxiety", True), ("insomnia", False)]


def _medications(text, on=REFERENCE, doc_type="progress_note"):
    return [fact for fact in extract(text, on, doc_type) if fact["fact_type"] == "medication"]


@pytest.mark.parametrize(
    "expression, expected, precision",
    [
        ("5 марта 2024 г.", "2024-03-05", "day"),
        ("2025-03-31", "2025-03-31", "day"),
        ("3.5.25", "2025-05-03", "day"),
        ("15052025", "2025-05-15", "day"),
        ("20250515", "2025-05-15", "day"),
        ("зимой", "2024-12-01", "month"),
        ("в феврале", "2025-02-01", "month"),
        ("в 2024 году", "2024-01-01", "year"),
        ("ровно две недели назад", "2025-06-04", "day"),
        ("три дня назад", "2025-06-15", "day"),
        ("два месяца назад", "2025-04-01", "month"),
        ("вчера", "2025-06-17", "day"),
        ("31.02.2025", None, "unknown"),
    ],
)
def test_absolute_and_relative_dates(expression, expected, precision):
    (fact,) = _medications(f"Начал принимать Золофт {expression}.")
    assert (fact["date"], fact["precision"], fact["action"], fact["intent"]) == (
        expected,
        precision,
        "start",
        "actual",
    )


def test_document_heading_and_unknown_relative_date():
    text = "Дата приёма: 11.03.2025\nСальбутамол стал применять три дня назад."
    assert _medications(text, None)[0]["date"] == "2025-03-08"
    (fact,) = _medications("Венлафаксин принимала неделю назад.", None)
    assert fact["date"] is None and fact["precision"] == "unknown"


def test_code_normalization_and_diagnostic_scope():
    text = "ГТР (Ф41.1). Диагноз: J45.9, СД 2-го типа. Возможно, ожирение."
    result = extract(text, REFERENCE, "discharge_summary")
    assert [(item["code"], item["uncertain"]) for item in result] == [
        ("F41.1", False),
        ("J45.9", False),
        ("E11", False),
        ("E66", True),
    ]
    assert normalize_candidate("medication", "Золофт") == ("N06AB06", "Сертралин")
    assert normalize_candidate("diagnosis", "Астма", "j45.9") == ("J45.9", "Бронхиальная астма")
    assert normalize_candidate("measurement", "СРБ") == ("1988-5", "С-реактивный белок")


def test_authors_family_and_explicit_medication_question():
    text = (
        "Врач: Что принимаете?\nПациент: Элицею, десять миллиграммов утром, с апреля.\n"
        "Врач: У вас была бессонница?\nПациент: Мама лечилась от ожирения.\n"
        "Информант: Он не принимает Атаракс."
    )
    result = extract(text, REFERENCE, "interview_transcript")
    assert [(item["author"], item["code"], item["action"]) for item in result] == [
        ("patient", "N06AB10", "taking"),
        ("informant", "N05BB01", "not_taking"),
    ]
    assert result[0]["dose"] == "10 мг"
    assert result[0]["date"] == "2025-04-01"
    assert result[1]["negated"]
    (informant,) = _medications("Сын принимает Золофт по полтаблетки.", doc_type="informant_record")
    assert informant["author"] == "informant"


def test_assertions_scope_and_negated_anxiety_event():
    text = (
        "Тремора, бессонницы и сердцебиения нет, но сильно устаю. Тревога не усилилась. "
        "Возможно, следует добавить дулоксетин 30 мг. Гиперсомния и повышенный аппетит, тяжесть в ногах."
    )
    result = {item["code"]: item for item in extract(text, REFERENCE, "interview_transcript")}
    assert set(result) == {
        "tremor",
        "insomnia",
        "palpitations",
        "fatigue",
        "anxiety_worsening",
        "N06AX21",
        "hypersomnia",
        "increased_appetite",
        "leaden_body",
    }
    assert {code for code, item in result.items() if item["negated"]} == {
        "tremor",
        "insomnia",
        "palpitations",
        "anxiety_worsening",
    }
    assert result["anxiety_worsening"]["fact_type"] == "event"
    assert result["N06AX21"]["uncertain"]
    assert result["N06AX21"]["intent"] == "prescription"


def test_medication_dose_change_evidence_actual_stop_and_mentions():
    text = (
        "😀\nРекомендации: Золофт 25 мг утром.\n"
        "С 19 июня повысить дозу с 25 до 50 мг.\n"
        "Со слов пациента принимал Золофт по 1/2 таблетки. Потом прекратил приём Золофта из-за тремора.\n"
        "В беседе упомянул метформин."
    )
    start, change, actual, stop, mention = _medications(text)
    assert (start["action"], start["intent"], start["dose"]) == ("prescribed", "prescription", "25 мг")
    assert (change["action"], change["date"], change["dose"], change["prior_dose"]) == (
        "change",
        "2025-06-19",
        "50 мг",
        "25 мг",
    )
    change_sources = [text[item["start"] : item["end"]] for item in change["evidence"]]
    assert "Золофт 25 мг утром" in change_sources[0]
    assert change_sources[1] == "С 19 июня повысить дозу с 25 до 50 мг"
    assert (actual["intent"], actual["author"], actual["dose"]) == ("actual", "patient", "0,5 таб.")
    assert (stop["action"], stop["intent"], stop["reason"]) == ("stop", "actual", "тремора")
    assert mention["action"] == "mention"


def test_measurements_and_bmi_preserve_mixed_units_and_sources():
    text = "СРБ < 6,5 мг/л; HbA1c 42 ммоль/моль. Рост 1,70 м; масса тела 90000 г."
    result = {item["code"]: item for item in extract(text, REFERENCE, "specialist_consultation")}
    assert result["1988-5"]["amount"] == 6.5 and result["1988-5"]["comparator"] == "<"
    assert result["4548-4"]["unit"] == "ммоль/моль"
    bmi = result["39156-5"]
    assert bmi["derived"] and bmi["amount"] == 31.1 and bmi["unit"] == "кг/м²"
    assert [text[item["start"] : item["end"]] for item in bmi["evidence"]] == [
        "Рост 1,70 м",
        "масса тела 90000 г.",
    ]
    assert extract("СРБ не измерялся.", REFERENCE, "progress_note")[0]["missing"]
    assert [item["derived"] for item in extract(text, REFERENCE, "progress_note") if item.get("derived")] == [True]
    explicit = extract(text + " ИМТ 30,9.", REFERENCE, "progress_note")
    assert [(item["amount"], item.get("derived")) for item in explicit if item["code"] == "39156-5"] == [
        (30.9, None)
    ]


def test_bmi_across_fragments_of_one_document():
    (height,) = extract("Рост 170 см", REFERENCE, "progress_note")
    (weight,) = extract("Вес 78,4 кг", REFERENCE, "progress_note")
    (bmi,) = derive_bmi([{**height, "fragment_id": 1}, {**weight, "fragment_id": 2}])
    assert bmi["amount"] == 27.1
    assert bmi["fragment_id"] == 1
    assert bmi["evidence"] == [
        {"fragment_id": 1, "start": 0, "end": 11},
        {"fragment_id": 2, "start": 0, "end": 11},
    ]
    assert derive_bmi([height, {**weight, "date": "2025-06-19"}]) == []


def _record(text, doc_id, on, doc_type="progress_note", status="unconfirmed"):
    return [
        {
            **item,
            "id": f"{doc_id}/{index}",
            "status": status,
            "sources": [{"doc_id": doc_id, "doc_date": on, "quote": text[item["start"] : item["end"]]}],
        }
        for index, item in enumerate(extract(text, date.fromisoformat(on), doc_type))
    ]


def test_courses_distinguish_prescription_from_report_and_detect_conflict():
    records = [
        *_record("Назначен Золофт 50 мг.", "visit", "2025-05-12"),
        *_record("Принимаю сертралин по 25 мг с 15 мая 2025.", "interview", "2025-05-30", "interview_transcript"),
        *_record("Повысить сертралин до 100 мг.", "visit2", "2025-06-02", status="confirmed"),
        *_record(
            "Пациент самостоятельно прекратил приём Золофта 10 июня 2025 из-за тремора.", "visit3", "2025-06-11"
        ),
        *_record("Золофт 300 мг.", "mention", "2025-06-11"),
        *_record("Назначен Золофт 301 мг.", "rejected", "2025-05-12", status="rejected"),
        *_record("Возможно, назначить Золофт 400 мг.", "plan", "2025-05-12"),
    ]
    result = summarize(records)
    courses = {item["basis"]: item for item in result["courses"]}
    assert courses["prescribed"]["doses"] == ["50 мг", "100 мг"]
    assert courses["prescribed"]["periods"][0]["end"] == "2025-06-02"
    assert courses["actual"]["doses"] == ["25 мг"]
    assert courses["actual"]["start"] == "2025-05-15"
    assert courses["actual"]["end"] == "2025-06-10"
    assert courses["actual"]["reason"] == "тремора"
    assert result["conflicts"][0]["fact_ids"] == ["visit/0", "interview/0"]
    assert len(result["conflicts"]) == 1


def test_courses_keep_intervals_and_allow_configured_short_break():
    records = [
        *_record("С 3 марта 2025 по 9 марта 2025 принимал Вентолин по 100 мкг.", "interview", "2025-05-30"),
        *_record("С 12 марта 2025 начал снова принимать Вентолин по 100 мкг.", "followup", "2025-05-31"),
        *_record("Не принимаю Вентолин с 1 апреля 2025.", "patient", "2025-06-01", "interview_transcript"),
    ]
    original = summarize(records)["courses"]
    assert [(item["start"], item["end"]) for item in original] == [
        ("2025-03-03", "2025-03-09"),
        ("2025-03-12", None),
    ]
    (joined,) = summarize(records, gap_days=3)["courses"]
    assert joined["doses"] == ["100 мкг"]
    assert joined["periods"][0]["end"] == "2025-03-09"
    assert joined["periods"][1]["start"] == "2025-03-12"


def test_dose_compares_units_and_sources_and_keeps_unknown_course_start():
    records = [
        *_record("Назначен Золофт 50 мг.", "exam", "2025-05-12"),
        *_record("Рекомендации: Золофт 0,05 г.", "summary", "2025-05-12"),
        *_record("Принимаю Золофт 0,025 г.", "words", "2025-05-12", "interview_transcript"),
        *_record("Золофт 500 мг.", "mention", "2025-05-12"),
    ]
    result = summarize(records)
    actual, prescribed = result["courses"]
    assert actual["basis"] == "actual" and actual["start"] is None
    assert prescribed["doses"] == ["50 мг"]
    (conflict,) = result["conflicts"]
    assert set(conflict["fact_ids"]) == {"words/0", "exam/0", "summary/0"}


@pytest.mark.parametrize("term", ["на 7 дней", "на неделю", "с 14 марта 2025 по 20 марта 2025"])
@pytest.mark.parametrize("report", ["Принимаю сертралин 30 мг.", "Не принимаю сертралин."])
def test_changed_dose_keeps_prescription_deadline(term, report):
    text = f"Назначен сертралин 50 мг {term}. Через два дня доза сертралина повышена до 100 мг."
    plan = _record(text, "exam", "2025-03-14")
    (course,) = summarize(plan)["courses"]
    assert course["end"] == "2025-03-20"
    assert [(p["start"], p["end"]) for p in course["periods"]] == [
        ("2025-03-14", "2025-03-16"),
        ("2025-03-16", "2025-03-20"),
    ]
    assert course["periods"][-1]["end_precision"] == "day"
    final = _record(report, "final", "2025-03-20", "interview_transcript")
    (conflict,) = summarize(plan + final)["conflicts"]
    assert set(conflict["fact_ids"]) == {"exam/1", "final/0"}
    later = _record(report, "later", "2025-03-21", "interview_transcript")
    assert not summarize(plan + later)["conflicts"]


def test_changed_dose_has_its_own_duration_and_stop_supersedes_prescription():
    plan = _record("Назначен Золофт 25 мг на 5 дней.", "start", "2025-03-01")
    plan += _record("Повысить Золофт до 50 мг на 7 дней.", "change", "2025-03-03")
    (course,) = summarize(plan)["courses"]
    assert course["end"] == "2025-03-09"
    plan += _record("Отменить Золофт.", "stop", "2025-03-05")
    report = _record("Не принимаю Золофт.", "report", "2025-03-06")
    assert not summarize(plan + report)["conflicts"]
    assert summarize(plan)["courses"][0]["periods"][-1]["end"] == "2025-03-05"


def test_change_in_another_document_replaces_previous_dose_inside_explicit_interval():
    plan = _record("С 5 марта 2025 по 11 марта 2025 назначен Золофт 50 мг.", "first", "2025-03-05")
    plan += _record("Повысить Золофт до 100 мг.", "second", "2025-03-07")
    report = _record("Принимаю Золофт 100 мг.", "report", "2025-03-09")
    assert not summarize(plan + report)["conflicts"]
    assert summarize(plan)["courses"][0]["periods"][-1]["end"] == "2025-03-11"


def test_daily_dose_is_not_a_concentration_or_single_administration():
    plan = _record("Принимать метформин 0,5 г / сутки.", "plan", "2025-01-21")
    assert plan[0]["dose"] == "0,5 г/сут"
    for dose in ("500 мг/сут", "250 мг два раза в день", "1 таблетку", "5 мг / мл по 10 мл"):
        report = _record(f"Принимаю метформин {dose}.", "report", "2025-01-21")
        assert not summarize(plan + report)["conflicts"]
    report = _record("Принимаю метформин 250 мг/сут.", "report", "2025-01-21")
    assert summarize(plan + report)["conflicts"][0]["kind"] == "dose"
    (liquid,) = _medications("Назначен метформин 5 мг / мл по 10 мл.")
    assert liquid["strength"] == "5 мг / мл" and liquid["dose"] == "10 мл"


def test_separate_actions_and_shared_negation():
    items = _medications("Сертралин 25 мг отменён, метформин 30 мг назначен.")
    assert [(i["action"], i["dose"]) for i in items] == [("stop", "25 мг"), ("prescribed", "30 мг")]
    items = _medications("Золофт и метформин не назначались.")
    assert len(items) == 2 and all(i["negated"] for i in items)
    assert not summarize(items)["courses"]
    items = _medications("Золофт 0,025 г отменён, назначены метформин 500 мг и дулоксетин 30 мг.")
    assert [i["action"] for i in items] == ["stop", "prescribed", "prescribed"]


def test_family_history_and_own_symptoms_are_separate():
    text = "Маме назначен Золофт. У отца тревога, у меня бессонница. Дрожь не беспокоит."
    items = extract(text, REFERENCE, "interview_transcript")
    assert [(i["code"], i["negated"]) for i in items] == [("insomnia", False), ("tremor", True)]
    assert not extract("Со слов матери, у отца тревога.", REFERENCE, "progress_note")


def test_subject_changes_inside_one_reply():
    text = (
        "Пациент: У подруги бронхиальная астма. У моего отца диабет, принимает метформин.\n"
        "Мать: Я принимаю дулоксетин 60 мг, а пациент сертралин не принимает."
    )
    (item,) = extract(text, REFERENCE, "interview_transcript")
    assert (item["label"], item["author"], item["action"]) == ("Сертралин", "informant", "not_taking")
    assert not summarize([item])["courses"]


def test_ambiguous_relationship_is_not_a_treatment_course():
    (item,) = _medications("Сын принимает Золофт по полтаблетки.", doc_type="informant_record")
    assert item["subject"] == "unclear" and item["review_reason"] == "subject"
    assert not summarize([item])["courses"]


@pytest.mark.parametrize("text", ["Один из двоих принимает венлафаксин", "В семье кто-то пьёт венлафаксин"])
def test_unspecified_person_needs_review_even_offline(text):
    (item,) = _medications(text)
    assert item["review_reason"] == "subject" and not summarize([item])["courses"]


@pytest.mark.parametrize(
    "prefix",
    ["Если бессонница сохранится,", "Планирую", "При отсутствии эффекта", "Если нет эффекта, через неделю"],
)
def test_conditional_plan_does_not_open_course(prefix):
    items = _medications(f"{prefix} начать сертралин 25 мг. Затем 50 мг.")
    assert items and all(i["uncertain"] for i in items)
    assert not summarize(items)["courses"]


def test_short_dates_end_only_interval_and_frequency():
    (past,) = _medications("С 28.12 по 04.01 принимала Золофт через день.")
    assert (past["date"], past["end_date"]) == ("2024-12-28", "2025-01-04")
    assert past["frequency"] == "через день"
    (current,) = _medications("Назначен Золофт 25 мг до 24 июня.")
    assert (current["date"], current["end_date"]) == (REFERENCE.isoformat(), "2025-06-24")
    (change,) = _medications("Повысить Золофт с 0.05 до 0.1 г.")
    assert (change["date"], change["dose"], change["prior_dose"]) == (REFERENCE.isoformat(), "0,1 г", "0,05 г")
    (fraction,) = _medications("Повысить Золофт с 1.25 до 2.5 мг.")
    assert fraction["date"] == REFERENCE.isoformat() and fraction["prior_dose"] == "1,25 мг"
    (daily,) = _medications("Принимаю сертралин 25 мг через день.")
    assert daily["date"] == REFERENCE.isoformat()


def test_ambiguous_intervals_and_units_do_not_create_exact_values():
    (reverse,) = _medications("С 15.03.2025 по 11.03.2025 принимал метформин.")
    assert reverse["date"] is None and reverse["precision"] == "unknown"
    (interval,) = _medications("Назначен Золофт 25 мг на 2–3 дня.")
    assert "duration_days" not in interval
    result = extract("Рост 170 см, вес 120 фунтов. СРБ 6 мг/дл. СРБ 10.02.2025.", REFERENCE, "progress_note")
    assert [item["code"] for item in result] == ["8302-2"]
