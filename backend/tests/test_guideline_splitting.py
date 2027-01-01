"""Автоматические предложения разделения и совместимость с правками эксперта."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.guideline_checks import _apply_projection
from app.hypotheses.checks import findings, projected_document
from app.hypotheses.comparison import split_pages
from app.hypotheses.import_guidelines import Guideline
from app.hypotheses.missing_points import embedded_points, split_comment

FIRST = "Для первого случая рекомендуется повторить наблюдение."
SECOND = "Для второго случая рекомендуется дополнительная сверка."
NOTE = "Комментарий: Уточнить формулировку по источнику."
GRADES = "Уровень убедительности рекомендации — В (уровень достоверности рекомендации — 2)."


def _check():
    comment = f"{NOTE} {FIRST} {GRADES} {SECOND} УУР A, УДД 1. Комментарий: На следующей странице."
    item = {
        "id": "K102", "page": 8, "section_no": "1.2", "section": "Проверка", "text": "Первая запись.",
        "comment": comment, "uur": "C", "udd": 4, "continues": None, "source_section": None,
    }
    doc = {"id": "KR99", "version": "2", "title": "Учебная КР", "source_file": "пример.pdf", "pages": 12,
           "items": [item]}
    start = comment.index("первого")
    rows = [
        {"kind": "page", "quote": SECOND[:20], "reason": "boundary"},
        {"kind": "edit", "id": "K102", "field": "comment", "before": "первого", "after": "другого",
         "start": start, "end": start + len("первого")},
    ]
    return SimpleNamespace(
        snapshot=doc, edition_id="test", published_id=None, progress={
            "results": {"8": rows}, "decisions": {}, "split_pages": split_pages([item], 8, FIRST, SECOND),
        },
    )


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_split_and_edit_in_both_orders_without_losing_text(order):
    check = _check()
    before = deepcopy(check.snapshot)
    doc = Guideline.model_validate(before)
    rows = list(findings(check))
    assert rows[0]["kind"] == "split" and rows[0]["end_page"] == 9
    for index in order:
        old = projected_document(check)
        row = rows[index]
        check.progress["decisions"][row["key"]] = {"action": "apply", "ids": ["K103", "K104"]}
        _apply_projection(doc, old, projected_document(check), row)
    assert len(doc.items) == 3 and doc.items[0].comment == NOTE
    assert doc.items[1].text == FIRST.replace("первого", "другого")
    assert doc.items[2].text == SECOND and doc.items[2].page == 9
    assert [(i.uur, i.udd) for i in doc.items] == [("C", 4), ("B", 2), ("A", 1)]
    assert doc.items[2].comment == "Комментарий: На следующей странице."
    assert check.snapshot == before
    for index in reversed(order):
        old = projected_document(check)
        row = rows[index]
        del check.progress["decisions"][row["key"]]
        _apply_projection(doc, old, projected_document(check), row)
    assert doc.model_dump() == before


def test_no_loss_after_editor_change_and_no_levels_from_bracketed_explanation():
    check = _check()
    doc = Guideline.model_validate(check.snapshot)
    doc.items[0].comment += " Важное уточнение."
    row = next(findings(check))
    check.progress["decisions"][row["key"]] = {"action": "apply", "ids": ["K103", "K104"]}
    with pytest.raises(HTTPException) as exc:
        _apply_projection(doc, check.snapshot, projected_document(check), row)
    assert exc.value.status_code == 409 and doc.items[0].comment.endswith("уточнение.")
    assert not embedded_points("Комментарий: В исследовании (УУР-С; УДД-5) есть пояснение.")


def test_explicit_incomplete_level_is_not_filled_by_guess():
    original = _check().snapshot["items"][0]
    original["comment"] = NOTE + " " + FIRST + " Уровень убедительности рекомендаций С (уровень достоверности доказательств)."
    plan = split_comment(original)
    assert plan["remaining"] == NOTE
    assert plan["items"][0]["udd"] == "not_stated" and plan["items"][0]["text"] == FIRST
