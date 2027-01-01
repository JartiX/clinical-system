"""Выбор границ лечебных схем и событий по структуре вымышленных записей."""

import pytest

from app.extraction.rules import extract
from app.facts.courses import summarize
from app.facts.medication import daily_count, frequency_key


def _read(text, kind="progress_note"):
    return extract(text, None, kind)


def test_shared_use_after_unknown_names_keeps_its_own_amount_and_time():
    first, second, drug = _read("Принимаю неизвестин 5 мг утром, тестолин 7 мг днём, дулоксетин 30 мг вечером.")
    assert [r["dose"] for r in (first, second)] == ["5 мг", "7 мг"]
    assert all(not r["code"] and r["review_reason"] == "meaning" for r in (first, second))
    assert (drug["action"], drug["intent"], drug["dose"], drug["frequency"]) == (
        "taking", "actual", "30 мг", "вечером",
    )
    (separate,) = _read("Отменить неизвестин 5 мг утром, т. Метформин 750 мг.")
    assert separate["action"] != "stop" and separate["dose"] == "750 мг"


def test_semicolon_keeps_action_as_evidence_not_the_other_dose():
    text = "Принимаю дулоксетин 30 мг; метформин 500 мг вечером; сертралин 25 мг утром."
    first, second, third = _read(text)
    assert all(f["action"] == "taking" and f["intent"] == "actual" for f in (first, second, third))
    assert [f["dose"] for f in (first, second, third)] == ["30 мг", "500 мг", "25 мг"]
    assert [text[q["start"]:q["end"]] for q in third["evidence"]] == [
        "Принимаю дулоксетин 30 мг", "сертралин 25 мг утром",
    ]


def test_list_context_ends_with_another_action_or_speaker():
    drugs = _read("Принимаю сертралин 25 мг; отменить метформин 500 мг; дулоксетин 30 мг.")
    assert [f["action"] for f in drugs] == ["taking", "stop", "mention"]
    (other,) = _read("Врач: Назначения:\nПациент: Сертралин 25 мг.", "interview_transcript")
    assert other["intent"] == "mention"


@pytest.mark.parametrize("separator", [", ", " и "])
def test_each_preposed_dose_belongs_to_the_following_name(separator):
    a, b = _read("Принимаю 25 мг сертралина" + separator + "30 мг дулоксетина.")
    assert (a["dose"], b["dose"]) == ("25 мг", "30 мг")
    assert a["action"] == b["action"] == "taking"


def test_plan_can_start_inside_a_line_and_ends_before_a_new_statement():
    drugs = _read("Осмотр окончен. План терапии т. Дулоксетин 30 мг, т. Сертралин 50 мг.")
    assert [f["intent"] for f in drugs] == ["prescription", "prescription"]
    _, event = _read("План лечения: сертралин 25 мг. Вчера была госпитализация.")
    assert event.get("intent") != "prescription"


@pytest.mark.parametrize("heading", ["Назначения:", "План лечения:", "Рекомендации:"])
def test_heading_included_in_evidence_across_lines(heading):
    source = heading + "\n2) т. Сертралин 25 мг на ночь.\nЗатем был осмотр. Вчера была госпитализация."
    drug, *events = _read(source)
    assert (drug["action"], drug["intent"], drug["dose"]) == ("prescribed", "prescription", "25 мг")
    quotes = [source[q["start"]:q["end"]] for q in drug["evidence"]]
    assert quotes[0].rstrip(":") == heading.rstrip(":") and quotes[1:] == ["2) т. Сертралин 25 мг на ночь"]
    assert events and all(event.get("intent") != "prescription" for event in events)


@pytest.mark.parametrize("scheme", [
    "20 мг утром и 15 мг вечером",
    "15 мг в обед, с ■ по 30 мг на ночь",
    "50 мг 2 раза в сутки по 25 мг утром/днем",
])
def test_multi_dose_retains_complete_schedule(scheme):
    (item,) = _read(f"Назначен сертралин {scheme}.")
    assert item["dose"] == item["dose_text"] == scheme
    assert item["quality_issue"] == "dose" and item["review_reason"]
    assert not summarize([item])["courses"]


def test_compound_and_abbreviation_are_never_converted_to_invented_masses():
    (total,) = _read("Дулоксетин 30 мг + 60 мг утром.")
    assert total["dose"] == "30 мг + 60 мг" and total["frequency"] == "утром"
    (compact,) = _read("Принимаю: тестолин 2т/утро, сертралин 1т/вечер.")
    assert compact["dose"] == "1т" and compact["frequency"] == "вечер"
    assert compact["dose_text"] == "1т/вечер" and compact["review_reason"]
    assert daily_count("2 раза в день утром/вечером") == 2
    assert frequency_key("1 р/д утром") != frequency_key("1 р/д вечером")


@pytest.mark.parametrize("another", ["т. тестоптин 75 мг вечером", "+ тестоптин 15 мг вечером",
                                      "таблетки ■ [15 мг], 15 мг в обед"])
def test_missing_separator_is_not_a_combined_dose(another):
    (item,) = _read("Сертралин 50 мг утром " + another)
    assert (item["dose"], item["frequency"]) == ("50 мг", "утром")


def test_structural_fields_are_not_events():
    assert not _read("Краткая информация о лечении и госпитализации: отделение терапевтическое.")
    (record,) = _read("Обследование и госпитализация состоялись.")
    assert not record["negated"]
    (mention,) = _read("Без психотерапии прогресса не будет.")
    assert not mention["negated"] and mention["intent"] == "mention" and mention["review_reason"]


def test_plan_in_numbered_list_and_referral_with_infinitive():
    (plan,) = _read("План обследования 1. Анализ крови 2. Консультация невролога.")
    (referral,) = _read("Направили пройти консультацию хирурга.")
    assert plan["intent"] == referral["intent"] == "prescription"
    (question,) = _read("Скажите про госпитализацию в прошлом году.", "informant_interview")
    assert question["author"] == "unknown" and question["intent"] == "mention"


@pytest.mark.parametrize("line_break", ["\n", "\r\n"])
def test_breaks_inside_list_preserve_action_frequency_and_offsets(line_break):
    source = line_break.join((
        "Принимаю тестолин 7 мг 2", "раза в день; метформин 750 мг", "на ночь.",
        "Назначен", "приём сертралина 25 мг утром.",
    ))
    unknown, actual, planned = _read(source)
    assert unknown["dose"] == "7 мг" and unknown["frequency"] == "2 раза в день"
    assert not unknown["code"] and unknown["review_reason"] == "meaning"
    assert (actual["action"], actual["dose"], actual["frequency"]) == ("taking", "750 мг", "на ночь")
    assert (planned["action"], planned["dose"], planned["frequency"]) == ("prescribed", "25 мг", "утром")
    evidence = [source[v["start"]:v["end"]] for v in actual["evidence"]]
    assert evidence == ["Принимаю", "метформин 750 мг" + line_break + "на ночь"]
    assert [source[v["start"]:v["end"]] for v in unknown["evidence"]] == [
        "Принимаю", "тестолин 7 мг 2" + line_break + "раза в день",
    ]
    assert source[planned["start"]:planned["end"]] == "Назначен" + line_break + "приём сертралина 25 мг утром"


def test_blank_line_before_bullets_and_author_change():
    actual, other = _read("Сейчас принимает:\n\n- Метформин 500 мг.\n\nСертралин 50 мг.")
    assert actual["intent"] == "actual" and actual["evidence"][0]["start"] == 0
    assert other["intent"] == "mention"


def test_new_study_does_not_depend_on_completed_lab_result():
    text = "Бланк №321 – микроорганизмы не обнаружены.\nЭКГ: ритм синусовый и ЧСС 70 уд/мин."
    values = _read(text)
    assert len(values) == 2 and all(not v.get("review_reason") for v in values)
    assert all(text[v["start"]:v["end"]].startswith("ЭКГ") for v in values)
    assert not _read("Бланк №321 – результаты не готовы.\nЭКГ сестры: ЧСС 70 уд/мин.")


def test_organization_name_is_not_a_procedure():
    facts = _read("Заключение клиники отделения психотерапии специалистом: F20.0.")
    assert not any(item["fact_type"] == "event" for item in facts)
    (event,) = _read("Пройден курс психотерапии.")
    assert event["fact_type"] == "event" and not event["negated"]


def test_administrative_field_wrap_and_actual_visit_remain_separate():
    text = "Сведения о пациенте и\r\nгоспитализации: отделение терапевтическое.\nГоспитализация состоялась."
    (event,) = _read(text)
    assert text[event["start"]:event["end"]] == "Госпитализация состоялась"


@pytest.mark.parametrize("role", ["interview_transcript", "informant_interview"])
def test_implicit_question_and_future_joint_action_do_not_define_speaker(role):
    (future,) = _read("Обсудим с вами сертралин.", role)
    (joint,) = _read("Мы проверим метформин.", role)
    (question,) = _read("Напомните про госпитализацию.", role)
    for fact in (future, joint, question):
        assert fact["author"] == "unknown" and fact["quality_issue"] == "author"
        assert fact["intent"] == "mention"


def test_previous_question_subject_requires_evidence_not_a_guess():
    source = "А что у неё было тогда?\n\nОбострение."
    (unclear,) = _read(source, "interview_transcript")
    assert unclear["review_reason"] == "subject"
    assert [source[s["start"]:s["end"]] for s in unclear["evidence"]] == ["А что у неё было тогда?", "Обострение"]
    (own,) = _read("А что у неё было тогда?\n\nУ меня обострение.", "interview_transcript")
    assert own.get("review_reason") != "subject"
