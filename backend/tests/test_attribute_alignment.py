"""Сверка числовых значений с синтетическими цитатами без обращения к модели."""

import pytest

from app.extraction.attribute_alignment import align_fields, matched_measurement
from app.extraction.rules import extract
from app.facts.schema import Fields


def _read(text):
    return extract(text, None, "progress_note")


def _fields(item, **extra):
    values = {k: v for k, v in item.items() if k in Fields.model_fields}
    return Fields.model_validate({**values, **extra})


def test_comma_in_explicit_number_does_not_change_other_fields():
    attrs = {"label": "Новая величина", "amount": "17,25", "unit": "мг", "author": "clinician"}
    aligned = align_fields(attrs, "measurement", "Новая величина 17,25 мг", [])
    assert aligned == {**attrs, "amount": 17.25}
    assert attrs["amount"] == "17,25"


@pytest.mark.parametrize(("amount", "quote"), [
    ("17,25", "Оценка 117,25"), ("17,25", "Оценка 17,256"), ("17,25", "Оценка ■17,25"),
    ("17,25", "Оценка 17,25 и повтор 17,25"), ("17,25", "Оценка 17,25?"),
    ("17,25", "Оценка 17,25/50"), ("1,2,3", "Оценка 1,2,3"), ("1,2", "Оценка 1,2.2026"),
    ("17,25", "Оценка <17,25"), ("17,25", "Оценка 15,25"), (True, "Оценка 1"),
])
def test_no_numeric_repairs_without_an_unambiguous_token(amount, quote):
    attrs = {"amount": amount}
    assert align_fields(attrs, "measurement", quote, []) is attrs


def test_unit_before_number_and_recalculation():
    text = "Рост (м) 1,70. Масса тела, кг: 65,5."
    facts = _read(text)
    height, weight = [v for v in facts if not v.get("derived")]
    assert (height["amount"], height["unit"], weight["amount"], weight["unit"]) == (1.7, "м", 65.5, "кг")
    assert next(f["amount"] for f in facts if f.get("derived")) == 22.7
    for item in (height, weight):
        quote = text[item["start"]:item["end"]]
        assert matched_measurement(_fields(item), quote, facts) is item


@pytest.mark.parametrize("text", [
    "Рост, см 170 м.", "Вес, кг 75 г.", "Вес, кг 7■.", "Рост, см ■70.",
    "Рост, см 1 70.", "Вес, кг 50–70.", "Рост, см 12.02.2025.",
])
def test_leading_unit_does_not_override_invalid_or_conflicting_reading(text):
    assert not _read(text)


def test_pair_requires_correct_position_and_the_same_subject():
    text = "Артериальное давление 112/68 мм. рт. ст."
    high, low = _read(text)
    context = [high, low]
    for item, reversed_item in ((high, low), (low, high)):
        proposal = _fields(item, unit="мм рт ст")
        assert matched_measurement(proposal, text, context) is item
        assert matched_measurement(_fields(item, amount=reversed_item["amount"]), text, context) is None
        assert matched_measurement(_fields(item, author="patient"), text, context) is None
        assert matched_measurement(_fields(item, unit="кПа"), text, context) is None
        for change in ({"subject": "other"}, {"negated": True}, {"review_reason": "subject"},
                       {"derived": True}, {"unit_inferred": True}, {"comparator": ">"}):
            assert matched_measurement(proposal, text, [{**item, **change}]) is None


def test_no_transfer_from_another_measurement_or_implicit_unit():
    text = "ЧСС 88 в минуту"
    (item,) = _read(text)
    fields = _fields(item)
    assert matched_measurement(fields, text, [item]) is item
    for other in ("ЧСС 88", "Пульс 88 в минуту", "ЧСС 88 в минуту, повторно 75 в минуту", "ЧСС 88 в минуту?"):
        assert matched_measurement(fields, other, [item]) is None
    assert matched_measurement(fields, text, [item, item]) is None
    assert matched_measurement(_fields(item, code="другой"), text, [item]) is None


def test_drug_amount_is_aligned_only_in_the_same_literal_mention():
    text = "Принимаю сертралин 12,5мг вечером"
    (item,) = _read(text)
    attrs = {"label": item["label"], "author": item["author"], "dose": "12.5 мг",
             "action": "taking", "intent": "actual"}
    assert align_fields(attrs, "medication", text, [item]) == {**attrs, "dose": "12,5мг"}
    assert attrs["dose"] == "12.5 мг"
    for change in ({"dose": "12,5 г"}, {"dose": "125 мг"}, {"dose": "12,5 мг/сут"},
                   {"action": "prescribed"}, {"negated": True}):
        original = {**attrs, **change}
        assert align_fields(original, "medication", text, [item]) is original
    assert align_fields(attrs, "medication", text + " и метформин 25 мг", [item]) is attrs
    assert align_fields(attrs, "medication", text, []) is attrs
