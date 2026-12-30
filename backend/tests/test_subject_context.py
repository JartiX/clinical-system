"""Границы рассказа о другом лице и оснований для уточнения врачом."""

import pytest

from app.extraction.rules import extract

from .test_model_context import _read


@pytest.mark.parametrize(
    "person", ["тёти", "дяди", "свекрови", "попутчика", "сослуживца", "наставницы", "знакомой"]
)
def test_foreign_study_and_cropped_quote(person):
    text = f"ЭКГ {person}:\nЧСС 80 уд/мин\nQT 390 мс"
    assert not extract(text, None, "progress_note")
    assert _read(text, kind="measurement", quote="ЧСС 80 уд/мин", label="ЧСС", amount=80, unit="уд/мин") == (
        [],
        1,
    )
    own = extract(text + "\nЭКГ пациентки:\nЧСС 60\nQT 400 мс", None, "progress_note")
    assert sorted(f["amount"] for f in own) == [60, 400, 400]


@pytest.mark.parametrize("title", ["ЭКГ её:", "ЭКГ [скрыто]:", "ЭКГ кварбика:"])
def test_unresolved_heading_stays_visible_without_calculation(title):
    text = title + "\r\nЧСС 80\r\nQT 390 мс"
    facts = extract(text, None, "progress_note")
    assert len(facts) == 2 and not any(f.get("derived") for f in facts)
    for f in facts:
        assert f["review_reason"] == "subject" and f["subject"] == "unclear"
        assert title in [text[s["start"] : s["end"]] for s in f["evidence"]]


def test_ambiguous_header_controls_entire_lab_table():
    text = "Анализы [скрыто]:\nПоказатель Ед. изм. Норма 05.04.2025 06.04.2025\nКалий ммоль/л (3-4) 1 4"
    items = extract(text, None, "progress_note")
    assert [i["amount"] for i in items] == [1, 4]
    assert all(i["review_reason"] == "subject" and len(i["evidence"]) == 3 for i in items)


def test_separate_roles_and_subject_switch():
    text = (
        "Тётя: Я принимаю метформин. У пациента бессонница.\n"
        "Пациент: Тренеру назначили сертралин, мне назначен Золофт 25 мг. У меня тремор, у моей коллеги тревога."
    )
    items = extract(text, None, "interview_transcript")
    assert [(i["label"], i["author"]) for i in items] == [
        ("Бессонница", "informant"),
        ("Сертралин", "patient"),
        ("Тремор", "patient"),
    ]
    assert items[1]["dose"] == "25 мг" and not any(i.get("review_reason") for i in items)
    (report,) = extract("Со слов напарницы, у пациента бессонница.", None, "progress_note")
    assert report["author"] == "informant"
    assert not extract("Со слов напарницы, у дяди бессонница.", None, "progress_note")
    (plan,) = extract("Врач назначил сертралин 50 мг.", None, "progress_note")
    assert plan["intent"] == "prescription" and not plan.get("review_reason")


def test_same_words_can_be_a_schedule_or_a_subject():
    (f,) = extract("По рабочим дням после завтрака я принимаю сертралин.", None, "interview_transcript")
    assert not f.get("review_reason")
    assert not extract("Рабочим назначен сертралин.", None, "interview_transcript")


def test_pronoun_does_not_open_a_course_without_verification():
    text = "Пациент: Теперь о моём попутчике. Он принимает сертралин 50 мг."
    (f,) = extract(text, None, "interview_transcript")
    assert f["review_reason"] == "subject"
    assert [text[s["start"] : s["end"]] for s in f["evidence"]] == [
        "Теперь о моём попутчике",
        "Он принимает сертралин 50 мг",
    ]


@pytest.mark.parametrize("hint", ["О соседке.", "ервая фраза.", "Первая фраза. Чужие слова.", "", 42])
def test_subject_context_must_be_an_adjacent_quote(hint):
    text = "Первая фраза. Затем другое. Он принимает сертралин 50 мг"
    assert _read(text, quote="Он принимает сертралин 50 мг", subject_context=hint, subject="other") == ([], 1)


@pytest.mark.parametrize("gap", ["\n\n", " Ещё одно предложение. ", " Иначе "])
def test_subject_context_must_not_jump_between_passages(gap):
    text = "Рассказ о попутчике." + gap + "Он принимает сертралин 50 мг"
    assert _read(text, quote="Он принимает сертралин 50 мг", subject_context="Рассказ о попутчике.") == (
        [],
        1,
    )


def test_literal_unusual_schedule_cannot_be_invented_or_reassigned():
    schedule = "По понедельникам после завтрака"
    text = schedule + " я принимаю сертралин 50 мг"
    (result,), discarded = _read(text, frequency=schedule)
    assert not discarded and result["frequency"] == schedule.lower() and result["review_reason"] == "meaning"
    for error in [
        "ежедневно",
        "завтрака",
        "принимаю сертралин",
        "По вторникам после завтрака",
        "по понедельник",
    ]:
        assert _read(text, frequency=error) == ([], 1)
    assert _read(text + " и метформин", frequency=schedule) == ([], 1)
    assert _read("Сертралин 50 мг " + schedule, frequency=schedule) == ([], 1)


@pytest.mark.parametrize(
    "title", ["ЭКГ тёти:\nЗаключение ЭКГ:", "Жалоб нет. ЭКГ тёти:", "ЭКГ тёти:\nАнализ результатов:"]
)
def test_foreign_study_survives_nested_titles_and_preceding_sentence(title):
    text = title + "\nЧСС 80 уд/мин\nQT 390 мс"
    assert not extract(text, None, "progress_note")
    assert _read(text, kind="measurement", quote="ЧСС 80 уд/мин", label="ЧСС", amount=80, unit="уд/мин") == (
        [],
        1,
    )


def test_blank_line_alone_cannot_identify_the_patient():
    text = "ЭКГ тёти:\n\nЗаключение ЭКГ:\nЧСС 80\nQT 400 мс\nУ пациента пульс 65 уд/мин."
    facts = extract(text, None, "progress_note")
    assert [(f["amount"], f.get("review_reason")) for f in facts] == [
        (80, "subject"),
        (400, "subject"),
        (65, None),
    ]


@pytest.mark.parametrize(
    "phrase",
    [
        "ЭКГ у кардиолога: QT 400 мс, ЧСС 60 уд/мин.",
        "ЭКГ на консультации кардиолога:\nQT 400 мс\nЧСС 60 уд/мин",
        "Осмотр у терапевта: пульс 80 уд/мин.",
        "Невролог: У пациента тремор.",
        "Кардиолог: ЧСС 70 уд/мин.",
        "ДАД 80 мм рт. ст.",
        "АЛТ 20 Ед/л, АСТ 21 Ед/л.",
    ],
)
def test_examination_and_terminology_are_not_other_patients(phrase):
    items = extract(phrase, None, "progress_note")
    assert items and all(i["author"] == "clinician" and not i.get("review_reason") for i in items)


def test_topic_without_pronoun_and_explicit_change():
    text = "Пациент: Теперь о моей маме. Принимает сертралин 50 мг. Я принимаю метформин 500 мг."
    other, own = extract(text, None, "interview_transcript")
    assert other["review_reason"] == "subject" and len(other["evidence"]) == 2
    assert not own.get("review_reason")


@pytest.mark.parametrize("not_schedule", ["из-за тошноты", "с водой", "для сна"])
def test_other_details_are_not_a_schedule(not_schedule):
    assert _read("Принимаю сертралин " + not_schedule, frequency=not_schedule) == ([], 1)


def test_unrelated_previous_sentence_cannot_override_first_person():
    sentence = "Первое предложение."
    quote = "Я принимаю сертралин 50 мг"
    assert _read(sentence + " " + quote, quote=quote, subject="other", subject_context=sentence) == ([], 1)


def test_suggested_author_does_not_duplicate_a_measurement():
    from app.extraction.proposals import merge_proposals

    text = "Пульс 75 уд/мин"
    items = extract(text, None, "progress_note")
    proposals, _ = _read(
        text, kind="measurement", label="Пульс", amount=75, unit="уд/мин", doc_type="progress_note"
    )
    merge_proposals(items, proposals)
    assert len(items) == 1 and items[0]["author"] == "clinician"
