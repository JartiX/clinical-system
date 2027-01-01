"""Подсказки структуры на вымышленных документах без обращения к модели."""

from copy import deepcopy

import pytest

from app.hypotheses.structure import structure_findings

GRADE = "Уровень убедительности рекомендаций – С (уровень достоверности доказательств – 3)."
FIRST = "Рекомендуется сверить источник [11]."
SECOND = "Рекомендуется перечитать результат [12]."


def _item(number, text, page=1, comment="", **extra):
    return {
        "id": f"K{number:03}",
        "text": text,
        "comment": comment,
        "uur": "C",
        "udd": 3,
        "page": page,
        "section_no": "1.1",
        "section": "Вводная часть",
        "continues": None,
        **extra,
    }


def test_wrong_start_page_and_grade_on_next_sheet():
    snapshot = {"items": [_item(1, FIRST, 2), _item(2, SECOND, 1)]}
    original = deepcopy(snapshot)
    findings, spans = structure_findings(
        snapshot, [f"• {FIRST}\n1", f"{GRADE}\n2", f"• {SECOND}\n{GRADE}\n3"]
    )
    assert snapshot == original
    assert spans == {"K001": 2}
    assert findings["2"][0]["after"] == "1"
    assert findings["1"][0] == {
        "kind": "edit",
        "id": "K002",
        "field": "page",
        "before": "1",
        "after": "3",
        "start": 0,
        "end": 1,
        "end_page": 3,
    }


@pytest.mark.parametrize(
    "layers",
    [
        [f"{FIRST}\n{GRADE}"] * 2,
        [FIRST, "", GRADE],
        ["", f"{FIRST}\n{GRADE.replace('3', '4')}"],
        ["", f"Часть предложения. {FIRST}\n{GRADE}"],
        ["", f"{FIRST} Неучтённый текст.\n{GRADE}"],
        ["", f"{FIRST.replace('11', '1,1')}\n{GRADE}"],
    ],
)
def test_no_guess_on_repetition_gap_or_partial_evidence(layers):
    assert structure_findings({"items": [_item(1, FIRST)]}, layers) == ({}, {})


def test_explicit_list_stops_at_section_without_consuming_new_prose():
    comment = "Комментарий: примеры исходных материалов:"
    snapshot = {"items": [_item(1, FIRST, comment=comment), _item(2, SECOND, 2)]}
    findings, spans = structure_findings(
        snapshot,
        [
            f"• {FIRST}\n{GRADE}\n{comment}\n• таблица исходных измерений;",
            f"• подписанный протокол.\n2. Следующий раздел\nДругое пояснение.\n• {SECOND}\n{GRADE}",
        ],
    )
    (row,) = findings["1"]
    assert row["field"] == "comment" and row["end_page"] == spans["K001"] == 2
    assert row["before"] == comment[row["start"] : row["end"]]
    assert row["after"] == comment + "\n• таблица исходных измерений;\n• подписанный протокол."


@pytest.mark.parametrize(
    "tail",
    [
        "Новый самостоятельный абзац.",
        "• первый материал;\n• запись private@example.invalid.",
        "• первый материал;\n• рекомендуется вторая проверка.",
        "• первый материал;\n• второй материал.\nДругой раздел\nСамостоятельный абзац.",
    ],
)
def test_unconfirmed_text_or_contacts_are_not_copied(tail):
    comment = "Комментарий: перечень приложений:"
    findings, spans = structure_findings(
        {"items": [_item(1, FIRST, comment=comment), _item(2, SECOND)]},
        [f"• {FIRST}\n{GRADE}\n{comment}\n{tail}\n• {SECOND}\n{GRADE}"],
    )
    assert not spans
    assert findings == {"1": [{"kind": "page", "reason": "boundary", "id": "K001"}]}


def test_list_keeps_common_intro_across_pages_only_until_next_bullet():
    intro = "Рекомендуется сверить документы:\n− основной источник [21]."
    items = [_item(1, intro), _item(2, FIRST, 2), _item(3, SECOND, 2)]
    findings, _ = structure_findings(
        {"items": items},
        [
            f"• {intro}\n{GRADE}",
            f"− {FIRST}\n{GRADE}\n• {SECOND}\n{GRADE}",
        ],
    )
    (row,) = findings["2"]
    assert (row["id"], row["field"], row["after"]) == ("K002", "continues", "K001")


def test_heading_must_be_confirmed_and_context_is_never_deleted():
    heading = "2. Проверка нового документа"
    comment = "Комментарий: сверить источник."
    items = [_item(1, FIRST, 2, comment + " " + heading), _item(2, SECOND, 3)]
    pages = [f"• {FIRST}\n{GRADE}\n{comment}\n{heading}", f"• {SECOND}\n{GRADE}"]
    findings, _ = structure_findings({"items": items}, [heading + " ........ 2", *pages])
    assert findings["2"] == [{"kind": "page", "reason": "boundary", "id": "K001"}]
    assert {r["field"]: r["after"] for r in findings["3"]} == {
        "section_no": "2",
        "section": "Проверка нового документа",
    }
    assert structure_findings({"items": items}, ["", *pages])[0] == {}
