"""Частичное и полное ручное разделение не отменяются при разборе предложений."""

from copy import deepcopy

import pytest

from app.hypotheses.import_guidelines import Guideline
from app.hypotheses.manual_splits import apply_moved_edit, manual_split
from app.hypotheses.point_splitting import embedded_points
from app.hypotheses.review_plan import draft_findings, findings, projected_document

from .test_guideline_splitting import FIRST, NOTE, SECOND, _check


def _manual(check, indices=(0, 1)):
    split = next(findings(check))["split"]
    working = deepcopy(check.snapshot["items"])
    parent = working[0]
    segments = embedded_points(parent["comment"])
    for index in sorted(indices, reverse=True):
        target = segments[index]
        value = parent["comment"]
        parent["comment"] = (value[:target["start"]].rstrip() + "\n" + value[target["end"]:].lstrip()).strip()
        item = {**split["items"][index], "id": f"K{108-index}"}
        item["comment"] = item["comment"].removeprefix("Комментарий: ")
        working.insert(1, item)
    return working


@pytest.mark.parametrize("index", [0, 1])
def test_one_child_manually_moved(index):
    check = _check()
    working = _manual(check, (index,))
    split, _ = draft_findings(check, working)
    assert split["modified"] and not split.get("observation")
    assert not split["manual_complete"] and split["manual_items"] == {index: working[1]["id"]}
    assert not check.progress["decisions"]


def test_all_moved_and_edit_follows_its_subject():
    check = _check()
    working = _manual(check)
    split, edit = draft_findings(check, working)
    assert split["manual_ids"] == ["K108", "K107"]
    assert split["observation"]["reason"] == "manual_split" and split["decision"] is None
    assert edit["draft_point"] == "K108"
    assert not check.progress["decisions"]
    pages = check.progress["split_pages"]["K102"]
    doc = Guideline.model_validate({**check.snapshot, "items": working})
    before = projected_document(check)
    check.progress["decisions"][edit["key"]] = {"action": "apply"}
    after = projected_document(check)
    assert apply_moved_edit(doc, before, after, edit, pages) == {"K108"}
    assert doc.items[0].comment == NOTE and doc.items[2].text == SECOND
    assert doc.items[1].text == FIRST.replace("первого", "другого")
    assert draft_findings(check, doc.model_dump()["items"])[0]["manual_complete"]
    check.progress["decisions"].clear()
    assert apply_moved_edit(doc, after, before, edit, pages) == {"K108"}
    assert doc.model_dump()["items"] == working


@pytest.mark.parametrize("change", ["order", "page", "grade", "comment", "heading", "body", "removed", "duplicate"])
def test_different_draft_never_assumed_complete(change):
    check = _check()
    working = _manual(check)
    if change == "order":
        working[2], working[1] = working[1], working[2]
    elif change == "page":
        working[1]["page"] += 1
    elif change == "grade":
        working[1]["udd"] = 5
    elif change == "comment":
        working[2]["comment"] += " Другое условие."
    elif change == "heading":
        working[1]["section"] += " Исправлено"
    elif change == "body":
        working[0]["comment"] += " Новая оговорка."
    elif change == "removed":
        del working[1]
    elif change == "duplicate":
        working.append({**working[-1], "id": "K110"})
    assert not manual_split(check.snapshot["items"], working, "K102", check.progress["split_pages"]["K102"])
    split = draft_findings(check, working)[0]
    assert split["modified"] and not split.get("observation")


def test_review_does_not_change_previous_rejection():
    check = _check()
    working = _manual(check)
    key = next(findings(check))["key"]
    check.progress["decisions"][key] = {"action": "reject"}
    split, _ = draft_findings(check, working)
    assert split["manual_complete"] and not split.get("observation")
    assert split["decision"]["action"] == "reject"
