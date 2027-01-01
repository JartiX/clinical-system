"""Самостоятельные измерения без установленного словарного кода."""

from types import SimpleNamespace

import pytest

from app.extraction.model_evidence import Evidence
from app.extraction.quote_alignment import EvidenceWindow
from app.extraction.reading_evidence import reading_from_quote, verified_reading_unit
from app.extraction.review_discovery import Missing, _observation
from app.extraction.windows import Window


@pytest.mark.parametrize(("quote", "name", "amount", "unit"), [
    ("  Значение пробы, С 38.2.", "Значение пробы", 38.2, "С"),
    ("Значение пробы 39,1 С.", "Значение пробы", 39.1, "С"),
    ("Значение пробы (°C): 22,3.", "Значение пробы", 22.3, "°C"),
    ("ЧТД, в мин 23.", "ЧТД", 23, "1/мин"),
    ("ЧТД /мин 17.", "ЧТД", 17, "1/мин"),
    ("Демопоказатель 12,5 ммоль/л.", "Демопоказатель", 12.5, "ммоль/л"),
    ("Метка, мг/л: 0", "Метка", 0, "мг/л"),
    ("Метка | mmol/L | 5.4", "Метка", 5.4, "ммоль/л"),
    ("  12,4 мг/л — Демопоказатель", "Демопоказатель", 12.4, "мг/л"),
    ("Метка 3,2 10^9/л", "Метка", 3.2, "10⁹/л"),
    ("Метка 95%", "Метка", 95, "%"),
])
def test_exact_reading_uses_the_original_name_and_position(quote, name, amount, unit):
    item = reading_from_quote(quote)
    assert item["fact_type"] == "measurement" and item["code"] is None
    assert item["label"] == item["term_candidate"] == name
    assert item["term_position"] == quote.index(name)
    assert item["amount"] == amount and item["unit"] == unit
    assert item["review_reason"] == "meaning" and not item.get("qualitative")
    assert not item.get("comparator") and not item.get("date") and not item.get("author")
    verified_reading_unit(quote, quote.index(name), quote.index(name) + len(name), amount, unit)


@pytest.mark.parametrize(("sign", "expected"), [("<", "<"), ("≤", "≤"), (">=", "≥"), ("<=", "≤"), (">", ">")])
def test_bound_is_not_an_exact_value(sign, expected):
    quote = f"Метка, мг/л: {sign} 5"
    item = reading_from_quote(quote)
    assert item["amount"] == 5 and item["comparator"] == expected
    with pytest.raises(ValueError):
        verified_reading_unit(quote, 0, 5, 5, "мг/л")


@pytest.mark.parametrize("quote", [
    "Вес 70 кг", "Пульс 80 уд/мин", "АД 120/80 мм рт. ст.", "Метка 120/80 мм рт. ст.",
    "Метка 80 мм рт. ст.", "Метка 16 кПа", "Сертралин 5 мг", "Демолин 25 мг",
    "Лекарство 1 %", "Тестолин 25 мг/мл", "Раствор 2 г/л", "Доза 1 мг/л",
    "Метка 15 мг^2/л", "Метка 5 мин/л", "Метка 5 С/л", "Метка 3 кг/сут",
    "Сон 8 ч", "Дрожь 10 мин", "Повторялось 6 раз в день", "Тошнота 3 раза в неделю",
    "Встреча 12.06.2026", "Образец 2023 г.", "Метка 2–3 мг/л", "Метка -3 мг/л",
    "Метка 1■ мг/л", "Метка 4,■ мг/л", "Метка с 2020", "Метка 5",
    "Метка 15 мг/л, другая 12 мг/л", "Цель: метка 15 мг/л", "Метка 10 мг/л?",
    "Метка 5 мг/л или 15 мг/л", "Результат не измерен 25 %", "Метка 5 мг/л (норма 3-6)",
    "Метка 4,2 мг/л\nДругое 0,5 мг/л", "Метка около 5 мг/л", "Метка 3,5 мг/л/сут",
])
def test_non_readings_and_catalog_entries_are_not_reclassified(quote):
    assert reading_from_quote(quote) is None


@pytest.mark.parametrize("unit", ["мг", "мкг", "кПа", "мл"])
def test_explicit_reading_keeps_units_that_are_ambiguous_in_free_search(unit):
    quote = f"Демоизмерение 15 {unit}"
    assert reading_from_quote(quote) is None
    verified_reading_unit(quote, 0, len("Демоизмерение"), 15, unit)
    with pytest.raises(ValueError):
        verified_reading_unit(quote, 0, len("Демоизмерение"), 15, "ммоль/л")


def test_exact_verification_does_not_borrow_neighbouring_number_or_unit():
    quote = "Врач: Вес 80 кг, метка 3,5 мг/л"
    left = quote.index("метка")
    verified_reading_unit(quote, left, left + 5, 3.5, "мг/л")
    for amount, unit in [(80, "кг"), (80, "мг/л"), (3.5, "мг"), (3.5, None)]:
        with pytest.raises(ValueError):
            verified_reading_unit(quote, left, left + 5, amount, unit)
    for prefix in ("Не ", "Норма: ", "Цель: ", "План: "):
        with pytest.raises(ValueError):
            verified_reading_unit(prefix + "Метка 3,5 мг/л", len(prefix), len(prefix) + 5, 3.5, "мг/л")


@pytest.mark.parametrize("quote", ["Метка, мг/л 7,5.", "Метка 7.5 мг/л.", "7,5 мг/л — Метка."])
def test_observation_recovery_keeps_absolute_coordinates(quote):
    text = "Осмотр завершён. " + quote
    source = EvidenceWindow(text, Window(0, 0, len(text)), (), ())
    evidence = Evidence(source, text.index(quote), len(text))
    point = Missing(missing="observation", quote=quote, author="clinician", subject="patient")
    item = _observation(evidence, SimpleNamespace(text=text, doc_type="progress_note"), point, [], text)
    assert item["amount"] == 7.5 and item["unit"] == "мг/л"
    assert item["term_position"] == text.index("Метка")
    assert text[item["start"]:item["end"]] == quote
