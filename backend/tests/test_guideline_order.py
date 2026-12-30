"""Порядок дополнений и сохранность решений о разделении при пополнении отчёта."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.hypotheses import checks
from app.hypotheses.comparison import addition_order

from . import test_guideline_checks as api
from .test_guideline_splitting import _check

client = api.client
expert = api.expert
edit = api.edit
worker = api.worker

FIRST = "Первое предложение для проверки."
SECOND = "Второе предложение для проверки."
LAST = "Последнее предложение для проверки."


def test_missing_comment_link_is_not_a_decision_and_returns_if_rejected():
    quote = "Следующий абзац также продолжается на следующей странице."
    item = {"id": "K001", "page": 1, "comment": "Введение."}
    snapshot = {"items": [item]}
    progress = {"results": {
        "1": [{"id": item["id"], "kind": "edit", "field": "comment", "before": item["comment"],
               "after": item["comment"] + " " + quote, "end_page": 2}],
        "2": [{"kind": "page", "quote": quote, "reason": "missing"}],
    }, "decisions": {}}
    check = SimpleNamespace(snapshot=snapshot, progress=checks.link_continuations(snapshot, progress), published_id=None)
    edit, note = checks.findings(check)
    assert checks.awaiting_decision(edit)
    assert note["observation"]["related"] == ["1-0"] and not checks.awaiting_decision(note)
    assert not progress["decisions"] and "observations" not in progress
    check.progress["decisions"]["1-0"] = {"action": "reject"}
    assert checks.awaiting_decision(list(checks.findings(check))[1])
    progress["results"]["2"][0]["discarded"] = 1
    assert "observations" not in checks.link_continuations(snapshot, progress)


DETAILS = {"section_no": "1.1", "section": "Пример", "uur": "B", "udd": 2}


def _rows():
    return [
        {"kind": "addition", "candidate": {**DETAILS, "text": text, "comment": ""}}
        for text in (LAST, SECOND, FIRST)
    ]


def test_reverse_acceptance_and_reinsertion_match_original_through_api(expert, edit, worker, monkeypatch):
    def compare(pdf, page, snapshot, *args, **kwargs):
        if page != 3:
            return []
        original = snapshot["items"][0]["text"]
        return addition_order(_rows(), snapshot, page, f"{FIRST}\n{SECOND}\n{original}\n{LAST}")

    monkeypatch.setattr(checks, "compare_page", compare)
    url = api._start(expert, edit)
    for _ in range(3):
        assert worker.run()
    report = expert.get(url).json()
    original = report["passages"][0]["text"]

    def apply(i):
        response = expert.post(
            url + "/decision",
            json={
                "key": f"3-{i}",
                "action": "apply",
                "details": DETAILS,
                "draft_version": report["draft_version"],
                "updated_at": report["updated_at"],
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    for i in range(3):
        report = apply(i)
    assert [r["text"] for r in report["draft_passages"]] == [FIRST, SECOND, original, LAST]
    report = api._decide(expert, url, report, "3-1", "undo")
    assert [r["text"] for r in report["draft_passages"]] == [FIRST, original, LAST]
    report = apply(1)
    assert [r["text"] for r in report["draft_passages"]] == [FIRST, SECOND, original, LAST]


def test_existing_report_can_be_reindexed_without_touching_keys_or_decisions():
    snapshot = {"items": [{"id": "K001", "page": 1, "text": "Изначальная формулировка.", "comment": ""}]}
    old = {"results": {"1": _rows()}, "decisions": {}}
    for i, row in enumerate(old["results"]["1"]):
        item = {"id": f"K00{i + 2}", "page": 1, **row["candidate"]}
        old["decisions"][f"1-{i}"] = {"action": "apply", "item": item}
    original = deepcopy(old)
    layers = [f"{FIRST}\n{SECOND}\nИзначальная формулировка.\n{LAST}"]
    progress = checks.refresh_addition_order(snapshot, layers, old)
    assert old == original
    assert checks.refresh_addition_order(snapshot, layers, progress) == progress
    check = SimpleNamespace(snapshot=snapshot, progress=progress, published_id=None)
    assert [(r["key"], r["decision"]) for r in checks.findings(check)] == list(old["decisions"].items())
    assert [i["id"] for i in checks.projected_document(check)["items"]] == ["K004", "K003", "K001", "K002"]


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize("action", ["apply", "reject"])
def test_split_keeps_decision_when_results_grow(legacy, action):
    check = _check()
    rows = check.progress["results"]["8"]
    rows.pop(0)
    key = "8-1-K102" if legacy else next(r["key"] for r in checks.findings(check) if r["kind"] == "split")
    check.progress["decisions"][key] = {"action": action, "ids": ["K103", "K104"]}
    before = checks.projected_document(check)
    rows.extend(
        [
            {"kind": "page", "reason": "unreadable"},
            {"kind": "page", "reason": "boundary", "id": "K102", "structure": True},
        ]
    )
    (split,) = [r for r in checks.findings(check) if r["kind"] == "split"]
    assert split["key"] == key and split["decision"]["action"] == action
    assert checks.projected_document(check) == before
    del check.progress["decisions"][key]
    assert checks.projected_document(check) == check.snapshot


def test_unresolved_split_key_and_legacy_indexed_decision():
    check = _check()
    rows = check.progress["results"]["8"]
    boundary = rows.pop(0)
    key = next(r["key"] for r in checks.findings(check) if r["kind"] == "split")
    rows.append(boundary)
    assert next(r["key"] for r in checks.findings(check) if r["kind"] == "split") == key
    check.progress["decisions"]["8-1"] = {"action": "apply", "ids": ["K103", "K104"]}
    split = next(r for r in checks.findings(check) if r["kind"] == "split")
    assert split["key"] == "8-1" and split["decision"]["action"] == "apply"
    assert len(checks.projected_document(check)["items"]) == 3
