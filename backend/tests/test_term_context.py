"""Контекст резервного предложения в словарь без создания факта."""

from types import SimpleNamespace

import pytest

from app.extraction.quote_alignment import EvidenceWindow
from app.extraction.term_discovery import TermDiscovery, is_concept_name
from app.extraction.windows import Window


def _terms(text, name, kind, *, doc_type="progress_note", cropped=False):
    source = EvidenceWindow(text, Window(0, 0, len(text)), [], [])
    discovery = TermDiscovery(SimpleNamespace(doc_type=doc_type, patient=None))
    discovery.consider(source, kind, name if cropped else text, {"new_term": name})
    return discovery.remaining([])


@pytest.mark.parametrize("cropped", [True, False])
@pytest.mark.parametrize("text, name", [
    ("Смена работы: нет", "Смена работы"),
    ("Ранее смена работы (указать год и причину): нет", "смена работы"),
    ("Смена работы = отсутствует", "Смена работы"),
])
def test_form_label_is_not_an_event(text, name, cropped):
    assert not _terms(text, name, "event", doc_type="administrative_record", cropped=cropped)


@pytest.mark.parametrize("name", [
    "тестолин утром", "тестолин по необходимости", "тестолин 2 раза в день",
    "капсулы тестолина", "тестолин таблетки", "тестолин раствор", "р-р тестолина",
    "приём тестолина", "препараты для сна", "лекарства", "тестолин и примерол",
])
def test_medication_is_not_a_schedule_or_list(name):
    assert not _terms("В перечне " + name, name, "medication")


@pytest.mark.parametrize("text, name, kind, doc_type", [
    ("Смена работы не планируется", "Смена работы", "event", "administrative_record"),
    ("Поле: смена работы не указана", "смена работы", "event", "administrative_record"),
    ("Указана смена работы: временно", "смена работы", "event", "administrative_record"),
    ("Смена работы: нет", "Смена работы", "event", "interview_transcript"),
    ("Не отмечает звон в ушах", "звон в ушах", "symptom", "progress_note"),
    ("Нет жалоб на звон в ушах", "звон в ушах", "symptom", "administrative_record"),
    ("После занятий в ушах звенит", "в ушах звенит", "symptom", "interview_transcript"),
    ("Вчера руки ходуном ходят", "руки ходуном ходят", "symptom", "interview_transcript"),
    ("Тестолин 25 мг утром не назначен", "Тестолин", "medication", "progress_note"),
    ("Обсуждался раствор Рингера", "раствор Рингера", "medication", "progress_note"),
    ("Не назначали примерол форте", "примерол форте", "medication", "progress_note"),
    ("Не назначали примерол Т", "примерол Т", "medication", "progress_note"),
    ("В карте демолин + тестозол", "демолин + тестозол", "medication", "progress_note"),
    ("Демопоказатель: нет данных", "Демопоказатель", "measurement", "administrative_record"),
])
def test_clinical_name_survives_without_confirming_assertion(text, name, kind, doc_type):
    (term,) = _terms(text, name, kind, doc_type=doc_type)
    assert term["term_only"] and term["label"] == name
    assert term["term_position"] == text.index(name)
    assert not {"dose", "action", "negated", "subject"}.intersection(term)


@pytest.mark.parametrize("name", ["при нагрузке", "на работе", "быстро часто", "изменился ли голос"])
def test_dependent_phrase_only_filtered_for_dictionary(name):
    assert is_concept_name(name, "symptom")
    assert not _terms("Отмечено " + name, name, "symptom")
