"""Контроль переносов в вымышленных результатах осмотра."""

import pytest

from app.extraction.quote_alignment import EvidenceWindow, continues_line
from app.extraction.windows import Window

from .test_review_evidence import observation, review


@pytest.mark.parametrize("refs", [{"ref": 1}, {"ref": 2}, {"ref": 1, "end_ref": 2}])
@pytest.mark.parametrize("separator", ["\n", "\r\n  "])
def test_capitalized_final_word_belongs_to_compound_term(refs, separator):
    phrase = "Изменение структуры связки" + separator + "Трейтца."
    (item,) = review(phrase, [observation(**refs)])[0]
    assert item["label"] == "Изменение структуры связки Трейтца"
    assert phrase[item["start"]:item["end"]] == phrase
    assert item["term_literal"] == phrase[:-1]
    assert continues_line(phrase, len("Изменение структуры связки"))


@pytest.mark.parametrize("refs", [{"ref": 1}, {"ref": 2}, {"ref": 1, "end_ref": 2}])
def test_abbreviation_inside_finding_cannot_swallow_denial(refs):
    text = "Патол.\nизменений не выявлено."
    (result,) = review(text, [observation(**refs)])[0]
    assert result["label"] == "Патол. изменений не выявлено"
    assert result["negated"] is False


def test_uppercase_denial_still_finishes_the_result():
    text = "Изменения структуры\nНЕ ОБНАРУЖЕНЫ."
    (result,) = review(text, [observation(ref=1), observation(ref=2)])[0]
    assert result["label"] == "Изменения структуры НЕ ОБНАРУЖЕНЫ"


def test_only_final_punctuation_may_be_omitted_from_exact_quote():
    quote = "Реакция на нагрузку\nотрицательная"
    (result,) = review(quote + "!", [observation(quote=quote)])[0]
    assert result["term_literal"] == quote
    assert not review(quote + "?", [observation(quote=quote)])[0]


@pytest.mark.parametrize("text", [
    "Речь сохранена.\nДвижения свободны.",
    "Речь сохранена\nТонус в норме.",
    "Речь сохранена\nпациент: головная боль.",
    "Речь сохранена\n\nизменений нет.",
    "Изменение структуры связки\nМария.",
    "Изменение структуры связки\nИванов.",
    "Тонус сохранён\nпринимает сертралин.",
    "Тонус сохранён\nу брата бессонница.",
    "Движения ■\nне изменены.",
])
def test_range_does_not_authorize_another_message_or_hidden_text(text):
    assert not review(text, [observation(ref=1, end_ref=2)])[0]


def test_invalid_endpoints_and_non_observations_are_rejected():
    text = "Движения\nне ограничены."
    for fields in ({"end_ref": 1}, {"ref": 1, "end_ref": 3}, {"ref": 2, "end_ref": 1}):
        assert not review(text, [observation(**fields)])[0]
    assert not review(text, [observation(ref=1, end_ref=2, missing="symptom", label="Движения")])[0]
    assert not review(text, [observation(ref=1, end_ref=2, quote="Движения ограничены.")])[0]
    assert not review(text, [observation(ref=1, end_ref=2)], hidden=[(7, 11)])[0]


def test_masked_header_is_not_copied_and_ambiguity_stays_visible():
    prefix = "см.\nисследование №■■ (■■ г.) – "
    result = "Возбудители патологического процесса\nне обнаружены."
    text = prefix + result
    (item,) = review(text, [observation(ref=3)])[0]
    assert item["start"] == len(prefix) and item["end"] == len(text)
    assert "■" not in item["label"] and "не обнаружены" in item["label"]
    assert item["subject"] == "unclear" and item["review_reason"] == "subject"
    assert not review(text, [observation(ref=2, end_ref=3)])[0]
    assert not review("У матери (■■ г.) – " + result, [observation(ref=2)])[0]


def test_an_independent_local_finding_is_not_absorbed_by_the_first():
    first = "При осмотре отмечается изменение\nцвета кожи"
    text = first + ", а в покое —\nдрожание рук."
    local = [{"fact_type": "symptom", "start": text.index("дрожание"), "end": len(text)}]
    (item,) = review(text, [observation(ref=1), observation(ref=2)], local=local)[0]
    assert item["term_literal"] == first
    assert text[item["start"]:item["end"]] == first


def test_anchor_at_window_edge_cannot_read_the_other_line():
    text = "Изменение структуры связки\nТрейтца."
    stop = text.index("\n")
    with pytest.raises(ValueError):
        EvidenceWindow(text, Window(0, 0, stop), (), ()).paragraph(0, stop)
    with pytest.raises(ValueError):
        EvidenceWindow(text, Window(stop + 1, stop + 1, len(text)), (), ()).paragraph(stop + 1, len(text))
