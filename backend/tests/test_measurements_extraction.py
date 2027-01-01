"""Показания из текста, лабораторного бланка и заключения ЭКГ."""

from datetime import date

import pytest

from app.extraction.measurement_values import derive_qtc
from app.extraction.measurements import reference_status
from app.extraction.rules import extract

DAY = date(2025, 6, 12)


def measurements(text):
    return [f for f in extract(text, DAY, "progress_note") if f["fact_type"] == "measurement"]


def test_vitals_keep_pressure_pair_and_separate_pulse():
    text = "АД 128/79 мм рт. ст. Пульс 69 в минуту. ЧСС 70 уд./мин."
    facts = measurements(text)
    assert [(f["code"], f["amount"], f["unit"]) for f in facts] == [
        ("8480-6", 128, "мм рт. ст."),
        ("8462-4", 79, "мм рт. ст."),
        ("local:pulse", 69, "уд/мин"),
        ("8867-4", 70, "уд/мин"),
    ]
    assert all(text[f["start"] : f["end"]] == "АД 128/79 мм рт. ст." for f in facts[:2])
    assert [f["amount"] for f in measurements("САД 117, ДАД 77")] == [117, 77]
    high, low = measurements("Давление 120 на 78")
    assert high["unit_inferred"] and low["unit_inferred"]


@pytest.mark.parametrize(
    "text",
    [
        "У матери АД 146/87, пульс 84. ЧСС: 05.01.2025.",
        "ЭКГ матери:\nЧСС 80\nQT 390 мс",
        "У матери ЭКГ 05.04.2025:\nЧСС 80\nQT 390 мс",
        "Пример заполнения ЭКГ:\nЧСС 80\nQT 390 мс",
        "Анализы матери:\nГемоглобин 125 г/л (120–150)",
        "Анализы отца:\nПоказатель Ед. изм. Норма 05.04.2025 06.04.2025\nКалий ммоль/л (3-4) 1 4",
        "У отца АД 150/90 мм рт. ст., пульс 85.",
        "ЭКГ: ЧСС 70 QT 350 мс признаны недостоверными.",
        "При АД 140/90 назначить препарат. Измерить АД 125/85, пульс 80.",
        "Целевое АД 125/85. Пульс не измерялся.",
        "ЧСС 65-80 уд/мин. АД 10/04/2025.",
        "Пример заполнения: ЧСС 72, QT 400 мс. Пульс 65 признан недостоверным.",
        "Гемоглобин — норма 120–150 г/л. Глюкоза 4,5 ммоль/л аннулирована.",
    ],
)
def test_no_numeric_result_from_context(text):
    assert not [item for item in measurements(text) if "amount" in item]


def test_ecg_block_preserves_direct_and_calculated_values_and_dates():
    text = "ЭКГ от 06.05.2025:\nЧСС | 75 | уд/мин\nQT/QTc | 400/440 | мс"
    facts = {f["code"]: f for f in measurements(text)}
    assert {k: v["amount"] for k, v in facts.items()} == {
        "8867-4": 75,
        "8634-8": 400,
        "8636-3": 440,
        "76635-2": 447,
    }
    assert all(f["date"] == "2025-05-06" for f in facts.values())
    derived = facts["76635-2"]
    assert not facts["8636-3"].get("derived")
    assert derived["derived"] and derived["calculation"] == "bazett"
    assert derived["qt_ms"] == 400 and derived["heart_rate"] == 75
    assert [text[s["start"] : s["end"]] for s in derived["evidence"]] == text.splitlines()


def test_qtc_recalculation_requires_current_sources():
    facts = measurements("ЭКГ: ч.с.с. 72 QT=0,38 с.")
    direct = {f["code"]: f for f in facts if not f.get("derived")}
    qt, rate = direct["8634-8"], direct["8867-4"]
    assert qt["amount"] == 0.38 and qt["unit"] == "с"
    assert derive_qtc([qt, rate])[0]["amount"] == 416
    assert derive_qtc([qt, dict(rate, amount=60)])[0]["amount"] == 380
    assert not derive_qtc([rate])
    for changes in (
        {"subject": "other"},
        {"negated": True},
        {"review_reason": "subject"},
        {"uncertain": True},
        {"date": "2025-06-11"},
        {"amount": 0},
        {"unit": "мг"},
    ):
        assert not derive_qtc([dict(qt, **changes), rate])


@pytest.mark.parametrize(
    "text",
    [
        "ЭКГ: QT 0,38, ЧСС 70.",
        "ЭКГ: QT < 400 мс, ЧСС 70.",
        "ЭКГ: QT 410 мс, пульс 70.",
        "ЭКГ: QT 400 мс, ЧСС 75, ЧСС 82.",
        "ЭКГ: QT 380 мс, на повторной ЭКГ ЧСС 80.",
        "ЭКГ: ЧСС 80.\nЭКГ: QT 400 мс.",
        "ЭКГ от 15.03.2025: QT 400 мс. ЧСС 80 от 18.03.2025.",
        "ЧСС 72 уд/мин утром. Вечером QT 400 мс.",
        "ЭКГ: QT 400 мс. Повторно: ЧСС 90 уд/мин.",
        "ЭКГ: QT 400 мс. После нагрузки ЧСС 105.",
        "ЭКГ в 09:00: ЧСС 72 уд/мин, в 18:20 QT 400 мс.",
        "На ЭКГ раньше QT 410 мс, сегодня ЧСС 70.",
    ],
)
def test_no_unsafe_qtc_pair(text):
    assert not any(f.get("derived") for f in measurements(text))


def test_ecg_findings_are_individual_observations_with_polarity():
    text = (
        "ЭКГ: синусовый ритм, экстрасистолии не выявлены. Нарушение реполяризации. "
        "Диффузные изменения миокарда. Отрицательный зубец Т."
    )
    facts = measurements(text)
    assert all(f["qualitative"] and "amount" not in f for f in facts)
    assert {f["label"]: f["negated"] for f in facts} == {
        "Синусовый ритм": False,
        "Экстрасистолия": True,
        "Нарушение реполяризации": False,
        "Диффузные изменения миокарда": False,
        "Изменения зубца T": False,
    }


@pytest.mark.parametrize(
    ("line", "status"),
    [
        ("СРБ 5 мг/л (реф. <5)", "above"),
        ("СРБ 5 мг/л (≤ 5)", "within"),
        ("СРБ 5 мг/л (норма >5)", "below"),
        ("СРБ 5 мг/л (>= 5)", "within"),
        ("СРБ 5 мг/л", "unknown"),
        ("СРБ <5 мг/л (0–6)", "unknown"),
        ("СРБ 5 мг/л (0–6 мг/дл)", "unknown"),
        ("Гемоглобин 124 г/л (120–150 г/л у женщин, 130–170 у мужчин)", "unknown"),
        ("Гемоглобин 125 г/л (120–150) женщины, (130–170) мужчины", "unknown"),
        ("Калий;5,2;ммоль/л;3,5-5,1", "above"),
        ("СРБ 5 мг/л (6–0)", "unknown"),
        ("СРБ 5 (0–6)", "unknown"),
        ("СРБ 5 mg/l (0–6 мг/л)", "within"),
        ("Глюкоза 6.05 ммоль/л, норма 3.10-5.50 ммоль/л", "above"),
        ("Гемоглобин\t114\tг/л\t120-150", "below"),
        ("Лейкоциты | 4 | 10⁹/л | 4-9", "within"),
        ("ТТГ 2 мМЕ/л, норма от 0,4 до 4,0", "within"),
    ],
)
def test_document_reference_only(line, status):
    (result,) = measurements(line)
    assert result["date"] == DAY.isoformat()
    assert result["reference_status"] == status


def test_review_changes_status_only_if_units_agree():
    (result,) = measurements("Калий 4,5 ммоль/л (3,5–5,5)")
    assert result["reference_text"] == "3,5–5,5"
    assert reference_status(dict(result, amount=6)) == "above"
    assert reference_status(dict(result, amount=3)) == "below"
    assert reference_status(dict(result, unit="мг/л")) == "unknown"


@pytest.mark.parametrize("when", ["01-02-2025", "2025-02-01"])
def test_date_is_not_a_reference(when):
    (result,) = measurements("СРБ 4 мг/л " + when)
    assert result["date"] == "2025-02-01" and result["reference_status"] == "unknown"
    assert "reference_text" not in result


def test_multiple_lab_columns_with_line_breaks_and_source_rows():
    header = "Показатель Ед. изм. Норма 05.04.2025 06.04.2025"
    line = "Гемоглобин г/л (120–150) 135\r\n155"
    facts = measurements(header + "\r\n" + line + "\r\nКалий ммоль/л (3-4) 1 4")
    assert [(f["date"], f["amount"], f["reference_status"]) for f in facts] == [
        ("2025-04-05", 135, "within"),
        ("2025-04-06", 155, "above"),
        ("2025-04-05", 1, "below"),
        ("2025-04-06", 4, "within"),
    ]
    for fact in facts[:2]:
        assert [(header + "\r\n" + line)[s["start"] : s["end"]] for s in fact["evidence"]] == [header, line]
    assert not measurements(header + "\nКалий ммоль/л (3-4) 3")
    assert not measurements(header + "\nКалий ммоль/л (3-4) | | 3\n4")


def test_new_patient_study_after_relative():
    facts = measurements("ЭКГ матери:\nЧСС 80\nQT 390 мс\nЭКГ пациента:\nЧСС 60\nQT 400 мс")
    assert sorted(f["amount"] for f in facts) == [60, 400, 400]
    own = measurements("ЭКГ матери: ЧСС 80. У пациента ЧСС 72.")
    assert [f["amount"] for f in own] == [72]
