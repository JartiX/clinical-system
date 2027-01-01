"""Источник сообщения и автор документа для локального извлечения."""

import pytest

from app.extraction.reporting import asserted_author
from app.extraction.rules import extract


def _facts(text, doc_type="progress_note"):
    return extract(text, None, doc_type)


@pytest.mark.parametrize("text", [
    "Жалобы на дрожь и тревогу.",
    "Жалобы: дрожь, тревога.",
    "Жалобы при поступлении дрожь, тревога.",
    "Жалобы Дрожь и тревога.",
    "Жалобы\nДрожь и тревога.",
    "Жалобы на дрожь (продолжается 2 мес.), тревогу.",
    "Предъявляет жалобы на дрожь и тревогу.",
    "Сохраняются жалобы на дрожь и тревогу.",
    "Заключение сделано на основании жалоб на дрожь и тревогу.",
    "Со слов пациента: дрожь и тревога.",
    "Пациентка жалуется на дрожь и тревогу.",
])
def test_complaint_is_attributed_to_patient(text):
    facts = _facts(text)
    assert {row["code"] for row in facts} == {"tremor", "anxiety"}
    assert {row["author"] for row in facts} == {"patient"}


def test_complaint_heading_is_local():
    rows = _facts("Жалобы: тревога и дрожь. На осмотре: тремор. Объективно: АД 121/74 мм рт. ст.")
    assert [(row["code"], row["author"]) for row in rows] == [
        ("anxiety", "patient"),
        ("tremor", "patient"),
        ("tremor", "clinician"),
        ("8480-6", "clinician"),
        ("8462-4", "clinician"),
    ]


def test_description_as_observed_is_not_a_complaint():
    rows = _facts("Психический статус: отмечается тревога. При осмотре заметна дрожь.")
    assert {row["code"] for row in rows} == {"tremor", "anxiety"}
    assert {row["author"] for row in rows} == {"clinician"}


def test_record_author_is_not_the_named_reporter():
    text = "Врач: Пациент сообщает о тревоге."
    (fact,) = _facts(text)
    assert asserted_author(text, "progress_note", fact) == fact["author"] == "patient"


def test_patient_denial_preserves_author_and_meaning():
    (fact,) = _facts("Суицидальные мысли отрицает.")
    assert fact["author"] == "patient" and fact["negated"]
    (fact,) = _facts("При осмотре суицидальные мысли не выявлены.")
    assert fact["author"] == "clinician" and fact["negated"]


def test_reported_and_measured_numbers_keep_distinct_sources():
    text = "Со слов пациента, АД 147/91 мм рт. ст. При осмотре АД 119/73 мм рт. ст."
    assert [(row["amount"], row["author"]) for row in _facts(text)] == [
        (147, "patient"), (91, "patient"), (119, "clinician"), (73, "clinician"),
    ]


def test_relative_provides_evidence_about_patient():
    (fact,) = _facts("Со слов матери, у пациента возникла тревога.")
    assert fact["author"] == "informant"
    assert fact.get("subject", "patient") != "other"


@pytest.mark.parametrize("text", [
    "Со слов матери, у неё возникла тревога.",
    "Дочь сообщает, что она замечала дрожь.",
    "Со слов отца, он замечал дрожь.",
])
def test_informant_is_not_assumed_to_be_talking_about_patient(text):
    (fact,) = _facts(text)
    assert fact["author"] == "informant"
    assert fact.get("subject") in {"other", "unclear"}


def test_independent_observation_and_complaint_can_share_a_sentence():
    rows = _facts("Жалобы на дрожь, врач отмечает тревогу.")
    assert [(row["code"], row["author"]) for row in rows] == [
        ("tremor", "patient"), ("anxiety", "clinician"),
    ]


def test_report_of_an_examination_is_still_attributed_to_the_reporter():
    (fact,) = _facts("Со слов отца, при осмотре отмечена тревога.")
    assert fact["author"] == "informant"
    rows = _facts("Со слов пациента: дрожь Объективно: тремор.")
    assert [(row["code"], row["author"]) for row in rows] == [
        ("tremor", "patient"), ("tremor", "clinician"),
    ]


def test_doctor_as_actor_is_not_necessarily_the_source_of_the_report():
    (fact,) = _facts("Со слов пациента, врач выявил тремор.")
    assert fact["author"] == "patient"
    rows = _facts("Со слов пациента: дрожь, врач выявил тревогу.")
    assert [(row["code"], row["author"]) for row in rows] == [
        ("tremor", "patient"), ("anxiety", "clinician"),
    ]


def test_actor_in_direct_quote_does_not_replace_the_reporter():
    rows = _facts("Пациент сообщает: «Утром появилась дрожь, врач отметил тревогу».")
    assert {(row["code"], row["author"]) for row in rows} == {
        ("tremor", "patient"), ("anxiety", "patient"),
    }


def test_recipient_does_not_supply_the_author():
    text = "Матери сообщает, что возникла тревога."
    (fact,) = _facts(text)
    assert asserted_author(text, "progress_note", fact) is None


def test_plural_reporter_can_be_an_informant():
    (fact,) = _facts("Родители сообщают, что у пациента возникла тревога.")
    assert fact["author"] == "informant"


@pytest.mark.parametrize("text", [
    "Мать жалуется на дрожь.",
    "Жалобы матери на дрожь.",
    "Жалобы: у сестры дрожь.",
    "Сестра сообщает, что у неё тревога.",
    "Жалобы со слов ■■■ на дрожь.",
    "Сестре сообщает, что испытывает тревогу.",
])
def test_ambiguous_or_different_person_is_not_defaulted_to_patient(text):
    assert not any(row["author"] == "patient" for row in _facts(text))


def test_complaint_list_does_not_transfer_another_person():
    facts = _facts("Жалобы на тревогу, бессонницу, у сестры тремор.")
    assert {(f["code"], f["author"]) for f in facts if f.get("subject", "patient") == "patient"} == {
        ("anxiety", "patient"), ("insomnia", "patient"),
    }


def test_author_check_for_full_source_with_short_candidate_quotes():
    text = "Жалобы: дрожь. Объективно: дрожь усиливается."
    for position, expected in [(text.index("дрожь"), "patient"), (text.rindex("дрожь"), "clinician")]:
        item = {"start": position, "end": position + 5, "fact_type": "symptom", "code": "tremor"}
        assert asserted_author(text, "progress_note", item) == expected


def test_vague_reference_or_administrative_complaint_does_not_supply_author():
    text = "Разобрана жалоба. У пациента отмечена тревога."
    assert _facts(text)[0]["author"] == "clinician"
    text = "Жалобы на тревогу."
    assert _facts(text, "administrative_record")[0]["author"] == "unknown"
