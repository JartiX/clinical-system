"""Проверки на искусственных текстах с переносами, отрицанием и разными ролями."""

import json
from types import SimpleNamespace

import pytest

from app.extraction.meaning import review_window
from app.extraction.proposals import merge_proposals
from app.extraction.quote_alignment import EvidenceWindow
from app.extraction.review_changes import Observation, annotate
from app.extraction.rules import extract
from app.extraction.windows import Window
from app.facts.schema import corrected_value


def review(text, entries, *, local=(), found=(), hidden=(), kind="progress_note"):
    doc = SimpleNamespace(text=text, doc_type=kind, doc_date=None, patient=None)
    window = Window(0, 0, len(text))
    answer = list(found)
    requests = []

    def complete(prompt, **kwargs):
        assert kwargs == {"review": True}
        requests.append({})
        return json.dumps({"findings": entries}, ensure_ascii=False)

    gateway = SimpleNamespace(complete=complete, calls=requests)
    review_window(gateway, doc, window, text, answer, local, blocked=hidden)
    return answer, requests


def observation(**values):
    return {"missing": "observation", "author": "clinician", "subject": "patient", **values}


@pytest.mark.parametrize("ref", [1, 2])
@pytest.mark.parametrize("phrase", [
    "Тонус не\nизменен.",
    "При обследовании: без\nявных изменений.",
    "Рефлексы с обеих сторон\nсохранены.",
    "Патологических проявлений\r\n  не зафиксировано.",
])
def test_print_wrap_keeps_complete_finding_on_either_side(phrase, ref):
    items, _ = review(phrase, [observation(ref=ref)])
    (item,) = items
    assert item["label"] == " ".join(phrase.strip(".").split())
    assert item["qualitative"] and not item["negated"] and item["review_reason"] == "meaning"
    assert item["term_literal"] == phrase.strip(".")
    assert not item.get("code") and not item.get("term_candidate")
    assert phrase[item["start"]:item["end"]].rstrip(".") == phrase.rstrip(".")
    assert corrected_value(item, {"label": "Новая формулировка"})["qualitative"]


def test_overlapping_references_never_duplicate_one_observation():
    text = "Осмотр завершён.\nИзменения при движении\nне обнаружены."
    items, _ = review(text, [observation(ref=2), observation(ref=3), observation(ref=3)])
    assert len(items) == 1 and items[0]["label"] == "Изменения при движении не обнаружены"


@pytest.mark.parametrize("text,entry", [
    ("У сестры реакция сохранена.", observation(ref=1)),
    ("Реакция не выявлена.", observation(quote="Реакция")),
    ("Движения ■■■ и речь сохранены.", observation(ref=1)),
    ("Размеры увеличены?", observation(ref=1)),
    ("Отмечено покраснение.", observation(ref=1, quote="Отмечены изменения.")),
    ("Отмечено покраснение.", observation(ref=2)),
    ("Выражены изменения.", observation(ref=1, negated=True)),
    ("Выражены изменения.", observation(ref=1, subject="other")),
    ("Я заметил покраснение.", observation(ref=1, author="patient")),
    ("Назначен сертралин.", observation(ref=1)),
])
def test_observation_cannot_restore_mask_create_treatment_or_change_owner(text, entry):
    assert not review(text, [entry])[0]


def test_hidden_areas_and_cursor_cannot_be_crossed():
    text = "Тонус мышц\nне изменен."
    assert not review(text, [observation(ref=1)], hidden=[(12, 14)])[0]
    with pytest.raises(ValueError):
        EvidenceWindow(text, Window(0, 0, 10), [], []).paragraph(0, 10)
    with pytest.raises(ValueError):
        EvidenceWindow(text, Window(11, 11, len(text)), [], []).paragraph(11, len(text))


def test_words_and_numbers_are_not_rewritten_by_alignment():
    source = "Шум   в ушах. Показатель 10."
    proof = EvidenceWindow(source, Window(0, 0, len(source)), [], [])
    a, b = proof.locate("Шум в ушах")
    assert source[a:b] == "Шум   в ушах"
    for quote in ("Показатель 12", "Шум в глазах", "оказатель 10", "Показатель 1"):
        with pytest.raises(ValueError):
            proof.locate(quote)


def test_combined_author_and_subject_do_not_duplicate_the_complaint():
    text = "Жалобы на тревогу."
    item = {
        "fact_type": "symptom", "label": "Тревога", "author": "clinician", "code": "anxiety",
        "subject": "unclear", "review_reason": "subject", "start": 0, "end": len(text),
    }
    _, calls = review(text, [
        {"i": 0, "issue": "author", "author": "patient"},
        {"i": 0, "issue": "subject", "subject": "patient"},
    ], local=[item])
    assert not calls[-1].get("review_incomplete")
    assert item["review_reason"] == "meaning" and item["subject"] == "patient"
    assert item["author"] == "clinician" and item["model_suggestion"] == {"author": "patient"}


def test_mixed_reviews_are_isolated_and_not_diagnoses():
    text = "Просто пример. Ночная усталость."
    item = {"start": 0, "end": 14, "fact_type": "event", "label": "Просто пример", "author": "unknown"}
    items, calls = review(text, [
        {"i": 0, "advice": "example"},
        {"missing": "diagnosis", "ref": 2, "label": "Несуществующий диагноз"},
    ], local=[item])
    assert calls[-1]["review_incomplete"] and not items
    assert item["review_advice"] == "example" and "model_suggestion" not in item
    assert "status" not in item


def test_author_proposal_merges_with_local_fact():
    a = {"fact_type": "symptom", "code": "tremor", "label": "Тремор", "start": 0, "end": 6,
         "author": "clinician", "subject": "patient"}
    items = [a]
    merge_proposals(items, [{**a, "author": "patient", "source_method": "model"}])
    assert len(items) == 1 and a["author"] == "clinician"
    assert a["model_suggestion"] == {"author": "patient"}
    assert a["quality_issue"] == "author" and a["review_reason"] == "meaning"


def test_reviewer_does_not_transfer_another_drugs_schedule_to_a_known_term():
    quote = "При отсутствии эффекта от сертралина, тестолин 10 мг вечером"
    (term,) = extract(quote, None, "progress_note")
    annotate(term, Observation(
        i=0, issue="action", action="prescribed", dose="10 мг", frequency="вечером",
    ), quote)
    assert "model_suggestion" not in term and not term.get("dose")


def test_heading_requires_checking_the_following_line():
    text = "Во время обследования\nуточнены жалобы."
    item = {"start": 0, "end": text.index("\n"), "fact_type": "event", "label": "обследования", "author": "clinician"}
    review(text, [{"i": 0, "advice": "heading"}], local=[item])
    assert "review_advice" not in item


def test_replacement_is_a_label_not_a_whole_reply():
    quote = "Утром я долго ощущал давление в висках"
    item = {"fact_type": "symptom", "label": "давление", "author": "patient"}
    annotate(item, Observation(i=0, issue="meaning", label=quote), quote)
    assert "model_suggestion" not in item
    annotate(item, Observation(i=0, issue="meaning", label="давление в висках"), quote)
    assert item["model_suggestion"] == {"label": "давление в висках"}
