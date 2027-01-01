"""Серии измерений на вымышленных фразах без обращения к БД."""

import pytest

from app.extraction.rules import extract
from app.extraction.series import split_series
from app.extraction.term_matching import _fold, _matches


@pytest.mark.parametrize(
    ("clause", "expected"),
    [
        ("АД 145/90, повторно 130/85 мм рт. ст.", [("АД", "130/85 мм рт. ст.")]),
        ("АД 145/90 и 130/85 мм рт. ст.", [("АД", "130/85 мм рт. ст.")]),
        ("Пульс 75 уд/мин, повторно 80 уд/мин.", [("Пульс", "80 уд/мин")]),
        ("Пульс 75, повторно:80 уд/мин.", [("Пульс", "80 уд/мин")]),
        ("Пульс 75 повторно 80 уд/мин.", [("Пульс", "80 уд/мин")]),
        ("Пульс 75, 80 и 85 уд/мин", [("Пульс", "80"), ("Пульс", "85 уд/мин")]),
        ("АД 145/90, 130/85 и пульс 75, 80", [("АД", "130/85"), ("пульс", "80")]),
        ("САД 145, повторно 130 мм рт. ст.", [("САД", "130 мм рт. ст.")]),
        ("Калий 5,6 ммоль/л и 5,3 ммоль/л.", [("Калий", "5,3 ммоль/л")]),
        ("QT/QTc 400/440 мс, повторно 390/435 мс", [("QT/QTc", "390/435 мс")]),
        ("Вес 80 кг и 81 кг", [("Вес", "81 кг")]),
    ],
)
def test_series_spans(clause, expected):
    normalized = _fold(clause)
    hits = _matches(normalized)
    names = {hit.start: clause[hit.start : hit.end] for hit in hits}
    spans = split_series(normalized, hits)
    assert [(names[hit], clause[start:end]) for hit, start, end in spans] == expected


@pytest.mark.parametrize(
    "clause",
    [
        "АД 145/90, повторно АД 130/85",
        "Пульс 75–80 уд/мин",
        "Пульс 75 и 80–85 уд/мин",
        "Пульс 75, повторно 80–85 уд/мин",
        "Пульс 75, повторно 80 − 85 уд/мин",
        "Пульс 75 и 14.02.2026",
        "Пульс 75 и 15.07",
        "Пульс 75 и 20260715",
        "Пульс 75, повторно 12:50",
        "Пульс 75, повторно 80 мг",
        "Пульс 75 или 80",
        "Пульс 75, у отца 80",
        "Пульс 75, возраст 80 лет",
        "Пульс 75, повторно измерить 80",
        "Цель: пульс 75 и 80",
        "Пульс 75, рекомендовано измерить 80",
        "Калий 5,6 ммоль/л (3,5–5,5)",
        "Калий 5,6 ммоль/л, норма до 5,5",
        "Калий 5,6 ммоль/л и <5,5",
        "Пульс не измерен, повторно 80 уд/мин",
    ],
)
def test_no_series_for_other_numbers(clause):
    normalized = _fold(clause)
    assert split_series(normalized, _matches(normalized)) == []


@pytest.mark.parametrize("separator", [", повторно ", " и "])
def test_extract_pressure_series_keeps_paired_readings_and_original_quotes(separator):
    first = "АД 145/90"
    second = "130/85 мм рт. ст."
    text = "Осмотр. " + first + separator + second
    facts = extract(text, None, "specialist_consultation")

    assert [(fact["code"], fact["amount"]) for fact in facts] == [
        ("8480-6", 145),
        ("8462-4", 90),
        ("8480-6", 130),
        ("8462-4", 85),
    ]
    for fact in facts[2:]:
        assert text[fact["start"] : fact["end"]] == second
        assert fact["unit"] == "мм рт. ст."
        assert any(text[item["start"] : item["end"]] == second for item in fact["evidence"])


def test_extract_pulse_series_keeps_equal_values_separately():
    text = "Пульс 75 уд/мин, повторно 75 уд/мин, повторно 80 уд/мин."
    facts = extract(text, None, "specialist_consultation")
    assert [fact["amount"] for fact in facts] == [75, 75, 80]
    assert [fact["date"] for fact in facts] == [None, None, None]
    assert facts[1]["start"] == text.index("75 уд/мин", text.index("повторно"))
    assert [text[fact["start"] : fact["end"]] for fact in facts[1:]] == ["75 уд/мин", "80 уд/мин"]


def test_extract_series_does_not_transfer_an_explicit_unit():
    text = "Калий 5,6 ммоль/л и 5,3."
    facts = extract(text, None, "specialist_consultation")
    assert [(fact["amount"], fact["unit"]) for fact in facts] == [(5.6, "ммоль/л"), (5.3, None)]


@pytest.mark.parametrize(
    "suffix",
    [", повторно 80–85 уд/мин", " и 15.07.2026", ", повторно 80 мг", ", повторно измерить 80"],
)
def test_extract_does_not_emit_an_unconfirmed_repeat(suffix):
    facts = extract("Пульс 75 уд/мин" + suffix + ".", None, "specialist_consultation")
    assert {fact["amount"] for fact in facts} <= {75}


def test_two_rates_never_pick_a_convenient_pair():
    facts = extract("ЧСС 75 уд/мин и 70 уд/мин, QT 380 мс.", None, "progress_note")
    assert sorted(f["amount"] for f in facts) == [70, 75, 380]
    assert not any(f.get("derived") for f in facts)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("АД 145/90 мм рт. ст., ДАД 90 мм рт. ст.", "8462-4"),
        ("QT/QTc 400/440 мс, QTc 440 мс.", "8636-3"),
    ],
)
def test_explicit_repetition_of_second_member_of_pair(text, code):
    entries = [f for f in extract(text, None, "progress_note") if f["code"] == code]
    assert len(entries) == 2 and entries[0]["amount"] == entries[1]["amount"]
    assert entries[1]["measurement_position"] == text.index(", ") + 2
    assert entries[1]["evidence"][0]["start"] == entries[1]["measurement_position"]
