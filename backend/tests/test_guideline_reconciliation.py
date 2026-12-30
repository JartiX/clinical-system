"""Сверка локальных находок с существующими решениями на одном листе."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.hypotheses import checks
from app.hypotheses.reconciliation import check_structure
from app.hypotheses.review_plan import findings, projected_document


def _sample():
    points = []
    paragraphs = []
    for index, name in enumerate(("Первый", "Второй", "Третий"), 1):
        body = f"{name} пункт для сверки."
        comment = "Комментарий: Сохранить абзац."
        points.append(
            {
                "id": f"K{index:03}",
                "text": body,
                "page": 1,
                "section": "Осмотр",
                "section_no": "1",
                "comment": comment,
                "uur": "B",
                "udd": 2,
                "continues": None,
            }
        )
        paragraphs.append(f"• {body}\nУУР B, УДД 2.\n{comment}\n{name} новый абзац.")
    return {"items": points}, ["\n".join(paragraphs)]


def test_two_different_boundaries_survive_an_existing_page_issue_and_repeated_merge():
    snapshot, layers = _sample()
    initial = {
        "results": {"1": [{"kind": "page", "reason": "boundary", "id": "K001"}]},
        "decisions": {"1-0": {"action": "reviewed"}},
    }
    original = deepcopy(initial)
    progress = check_structure(snapshot, layers, initial)
    assert initial == original
    assert checks.check_structure(snapshot, layers, progress) == progress
    check = SimpleNamespace(snapshot=snapshot, progress=progress, published_id=None)
    first, second = findings(check)
    assert first["key"] == "1-0" and not checks.awaiting_decision(first)
    assert second["id"] == "K002" and checks.awaiting_decision(second)
    assert projected_document(check) == snapshot


def test_document_snapshot_and_decision_are_separate_from_verified_extension():
    snapshot, layers = _sample()
    old = snapshot["items"][0]["comment"]
    change = {
        "id": "K001",
        "field": "comment",
        "before": old,
        "after": old + " Первый новый абзац.",
        "source_pages": [1],
    }
    progress = check_structure(snapshot, layers, {"results": {"1": []}, "decisions": {}}, reviewed=[change])
    check = SimpleNamespace(snapshot=snapshot, progress=progress, published_id=None)
    first, second = list(checks.findings(check))
    assert first["field"] == "comment" and second["id"] == "K002"
    assert projected_document(check) == snapshot
    progress["decisions"][first["key"]] = {"action": "apply"}
    assert checks.projected_document(check)["items"][0]["comment"] == change["after"]
    assert snapshot["items"][0]["comment"] == old
    for bad in ({"before": "Не тот текст"}, {"after": "Сокращено."}):
        with pytest.raises(ValueError):
            check_structure(snapshot, layers, progress, reviewed=[{**change, **bad}])
