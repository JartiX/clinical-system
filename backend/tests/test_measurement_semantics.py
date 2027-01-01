"""Контекст, происхождение и значение вымышленных показаний."""

from collections import defaultdict
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.extraction.collection import collect
from app.extraction.model_attributes import validate_attributes
from app.extraction.model_evidence import Evidence
from app.extraction.quote_alignment import EvidenceWindow
from app.extraction.reading_evidence import reading_from_quote
from app.extraction.review_discovery import Missing, _observation
from app.extraction.rules import extract
from app.extraction.windows import Window
from app.facts.schema import Fields

DAY = date(2025, 6, 12)


def _read(text):
    return [row for row in extract(text, DAY, "progress_note") if row["fact_type"] == "measurement"]


def _quotes(text, row):
    return [text[item["start"]:item["end"]] for item in row.get("evidence") or [row]]


@pytest.mark.parametrize(
    ("text", "amount", "comparator"),
    [
        ("При нагрузке отмечает учащение пульса (до 114 ударов в минуту).", 114, "≤"),
        ("Пульс не выше 105 уд/мин.", 105, "≤"),
        ("ЧСС не ниже 72 уд/мин.", 72, "≥"),
        ("Пульс менее 76 уд/мин.", 76, "<"),
        ("ЧСС >= 65 уд/мин.", 65, "≥"),
    ],
)
def test_limit_is_not_a_precise_model_measurement(text, amount, comparator):
    (row,) = _read(text)
    assert row["amount"] == amount and row["comparator"] == comparator and not row["negated"]
    fields = Fields(fact_type="measurement", label=row["label"], author=row["author"], amount=amount, unit=row["unit"])
    with pytest.raises(ValueError):
        validate_attributes(fields, text, "unknown", DAY, [])
    with pytest.raises(ValueError):
        validate_attributes(fields, text, "unknown", DAY, [row])


def test_unknown_term_with_explicit_comparator():
    reading = reading_from_quote("Демопоказатель до 7 мг/л")
    assert reading["amount"] == 7 and reading["comparator"] == "≤"


@pytest.mark.parametrize("with_name", ["ЧСС ", ""])
def test_temporal_context_keeps_equal_readings_distinct(with_name):
    text = "ЧСС 92 уд/мин, после нагрузки " + with_name + "92 уд/мин."
    first, second = _read(text)
    assert first["amount"] == second["amount"] == 92
    assert not first.get("measurement_context")
    assert second["measurement_context"] == "после нагрузки"
    assert second["measurement_position"] > first["start"]
    assert any("после нагрузки" in quote for quote in _quotes(text, second))


def test_temporal_context_is_not_replaced_by_visit_date_or_matched_to_current_weight():
    text = "Вес при рождении ■■■■, рост 53 см. Сегодня вес 63 кг."
    height, weight = _read(text)
    assert height["amount"] == 53 and height["measurement_context"] == "при рождении"
    assert height["date"] is None and weight["date"] == DAY.isoformat()
    assert "при рождении" in _quotes(text, height)[0]
    fields = Fields(fact_type="measurement", label=height["label"], author=height["author"], amount=53, unit="см")
    with pytest.raises(ValueError):
        validate_attributes(fields, "рост 53 см", "unknown", DAY, [height])


def test_relative_conditions_stop_derivation_from_unrelated_values():
    assert not any(row.get("derived") for row in _read("Рост 170 см утром, вес 60 кг вечером."))
    assert not any(row.get("derived") for row in _read("ЭКГ: QT 390 мс. ЧСС после нагрузки 110 уд/мин."))


def test_unnamed_repeated_reading_keeps_relative_minutes():
    text = "Пульс 72 уд/мин, повторно через 15 минут 71 уд/мин."
    first, second = _read(text)
    assert first["amount"] == 72 and second["amount"] == 71
    assert second["measurement_context"] == "через 15 минут"
    assert "через 15 минут" in _quotes(text, second)[1]


@pytest.mark.parametrize(
    "text",
    [
        "Пульс 8 ■ уд/мин.", "АД 110/8■.", "ЧСС 7,■.", "Калий 4 5 ммоль/л.", "ИМТ -25.",
        "СРБ 25−30 мг/л.", "Пульс 70 уд/мин или 80 уд/мин.", "Лейкоциты 5 × 10.", "Пульс 7,5 ...",
    ],
)
def test_partial_or_range_reading_is_not_a_precise_value(text):
    assert not _read(text)


def test_incomplete_number_does_not_affect_a_following_field():
    text = "Пульс 7,5... ЧСС 76 уд/мин."
    (pulse,) = _read(text)
    assert pulse["amount"] == 76 and _quotes(text, pulse) == ["ЧСС 76 уд/мин"]


def test_urine_and_blood_results_are_not_assigned_one_code():
    text = (
        "Общий анализ мочи; Прозрачность нормальная; Эритроциты отсутствуют. "
        "Анализ крови: Эритроциты 4,3 (10^12/L)."
    )
    urine, blood = _read(text)
    assert urine["negated"] and urine["qualitative"] and not urine.get("missing")
    assert urine["specimen"] == "моча" and urine["code"] is None
    assert _quotes(text, urine) == ["Общий анализ мочи", "Эритроциты отсутствуют"]
    assert blood["code"] and blood["amount"] == 4.3 and not blood.get("specimen")


@pytest.mark.parametrize("plan", ["Сдать общий анализ мочи.", "ОАМ не проводился.", "Рекомендовано: ОАМ."])
@pytest.mark.parametrize("heading", ["Результаты исследований:", "Проведенные исследования", "Выполненные обследования."])
def test_non_result_study_does_not_change_specimen_of_next_result(plan, heading):
    readings = _read(plan + "\n" + heading + "\nЭритроциты 4,3 (10^12/L).")
    (result,) = [row for row in readings if row.get("amount") is not None]
    assert result["code"] == "local:erythrocytes" and not result.get("specimen")


def test_context_can_be_corrected_without_changing_the_reading():
    from app.facts.evidence import fact_key
    from app.facts.schema import corrected_value

    (reading,) = _read("ЧСС 92 уд/мин.")
    changed = corrected_value(reading, {"measurement_context": "после нагрузки"})
    assert changed["amount"] == reading["amount"]
    assert fact_key(changed, "doc") != fact_key(reading, "doc")
    assert not corrected_value(changed, {"fact_type": "event"})["measurement_context"]
    with pytest.raises(ValueError):
        corrected_value(reading, {"fact_type": "event", "measurement_context": "утром"})


def test_collected_cards_keep_timing_specimen_and_distinct_reading_keys():
    text = (
        "ЧСС 92 уд/мин, после нагрузки ЧСС 92 уд/мин. "
        "Микроскопия мочи: Эритроциты отсутствуют. Анализ крови: Эритроциты 4,3 (10^12/L)."
    )
    fragment = SimpleNamespace(id=uuid4(), text=text, start_offset=0, end_offset=len(text))
    doc = SimpleNamespace(text=text, logical_key="test-measurement", doc_date=DAY, fragments=[fragment])
    values, sources, report = {}, defaultdict(dict), {"rejected": 0}
    collect(doc, _read(text), values, sources, report)
    assert report["rejected"] == 0 and len(values) == len(sources) == 4
    after_key = next(key for key, row in values.items() if row.get("measurement_context") == "после нагрузки")
    assert any("после нагрузки" in source.quote for source in sources[after_key].values())
    urine_key = next(key for key, row in values.items() if row.get("specimen") == "моча")
    assert values[urine_key]["result_status"] == "not_detected" and values[urine_key]["code"] is None
    assert any("Микроскопия мочи" in source.quote for source in sources[urine_key].values())


def test_dated_rows_and_inline_specimen_use_source_material():
    text = (
        "Общий анализ мочи:\nПоказатель Ед. изм. Норма 05.04.2025 06.04.2025\n"
        "Глюкоза ммоль/л (0–1) 3 4"
    )
    first, second = _read(text)
    assert [(row["date"], row["amount"]) for row in (first, second)] == [("2025-04-05", 3), ("2025-04-06", 4)]
    assert all(row["specimen"] == "моча" and row["code"] is None for row in (first, second))
    assert all("Общий анализ мочи:" in _quotes(text, row) for row in (first, second))
    (urine,) = _read("Глюкоза в моче 3 ммоль/л.")
    assert urine["specimen"] == "моча" and urine["code"] is None
    fields = Fields(fact_type="measurement", label="Глюкоза", author=urine["author"], amount=3, unit="ммоль/л")
    with pytest.raises(ValueError):
        validate_attributes(fields, "Глюкоза 3 ммоль/л", "unknown", DAY, [urine])


def test_dated_columns_keep_a_bound_beside_an_exact_value():
    text = "Показатель Ед. изм. Норма 05.04.2025 06.04.2025\nКалий ммоль/л (3–6) <= 5 4"
    first, second = _read(text)
    assert first["amount"] == 5 and first["comparator"] == "≤" and first["reference_status"] == "unknown"
    assert second["amount"] == 4 and not second.get("comparator") and second["reference_status"] == "within"


def test_laboratory_absence_missing_and_pending_are_distinct():
    absence, missing, pending = _read("Эритроциты не обнаружены. СРБ не измерялся. Калий не готов.")
    assert absence["qualitative"] and absence["negated"] and not absence.get("missing")
    assert all(row["missing"] and not row.get("qualitative") and "amount" not in row for row in (missing, pending))
    assert [row["result_status"] for row in (absence, missing, pending)] == [
        "not_detected", "not_performed", "pending",
    ]


def test_named_values_in_mixed_examination_use_only_attested_units():
    text = "В легких дыхание везикулярное, хрипов нет, ЧДД 17. Щитовидная железа увеличена SpO2 96 %."
    rate, oxygen = _read(text)
    assert (rate["amount"], rate["unit"], oxygen["amount"], oxygen["unit"]) == (17, None, 96, "%")
    assert "ЧДД 17" in _quotes(text, rate)[0] and "SpO2 96 %" in _quotes(text, oxygen)[0]
    assert _read("ЧДД 18 дыханий в минуту")[0]["unit"] == "1/мин"


def test_slash_starts_a_valid_rate_unit_rather_than_an_incomplete_ratio():
    rows = {row["code"]: row for row in _read("ЭКГ: ЧСС 70/мин. QT 390 мс.")}
    rate, interval, corrected = (rows[code] for code in ("8867-4", "8634-8", "76635-2"))
    assert (rate["amount"], rate["unit"], interval["amount"]) == (70, "уд/мин", 390)
    assert corrected["derived"] and corrected["calculation"] == "bazett"


def test_model_validates_numeric_reading_after_a_dated_report_reference():
    quote = "СРБ по лабораторному бланку от 18.06.2025 — 3,50 мг/л."
    proposal = Fields(
        fact_type="measurement", label="С-реактивный белок", author="patient",
        amount=3.5, unit="мг/л", date=date(2025, 6, 18),
    )
    assert not _read(quote)
    row = validate_attributes(proposal, quote, "day", DAY, [])
    assert row["amount"] == 3.5 and row["date_origin"] == "text"


def _recover_observation(text, end=None, existing=()):
    window = Window(0, 0, len(text))
    source = EvidenceWindow(text, window, (), ())
    quote = Evidence(source, 0, end if end is not None else len(text))
    point = Missing(missing="observation", quote=quote.quote, author="clinician", subject="patient")
    return _observation(quote, SimpleNamespace(text=text, doc_type="progress_note"), point, existing, text)


@pytest.mark.parametrize("text", [
    "Исследование не проводилось", "отриц с обеих сторон", "Результат ожидается",
    "Метка 4 5 мг/л", "Метка 120/80 мм рт. ст.", "Метка >",
])
def test_review_does_not_promote_incomplete_or_unperformed_observation(text):
    assert _recover_observation(text) is None


def test_review_keeps_complete_negative_observations_and_adjacent_qualitative_result():
    negative = _recover_observation("В нижних долях хрипы не выслушиваются")
    assert negative and negative["qualitative"] and "не выслушиваются" in negative["label"]
    assert _recover_observation("Осмотр: патологических образований не обнаружено")["qualitative"]
    assert _recover_observation("Счетные операции с 3 ошибками, темп неустойчивый")["qualitative"]
    description = "Перистальтика усилена"
    text = description + ", SpO2 96 %."
    existing = _read(text)
    assert existing and existing[0]["amount"] == 96
    interpretation = _recover_observation(text, len(description), existing)
    assert interpretation and interpretation["qualitative"] and interpretation["label"] == description
