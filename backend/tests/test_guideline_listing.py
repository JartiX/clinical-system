"""Расчёт списка сверок, повторная привязка свидетельства и номера новых пунктов."""

from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from app.api.guideline_decisions import free_point_ids
from app.hypotheses.grade_review import grade_target
from app.hypotheses.review_plan import draft_findings, findings, projected_document
from app.models import GuidelineCheck

from . import test_guideline_checks as api
from .test_guideline_splitting import _check

client = api.client
expert = api.expert
edit = api.edit
worker = api.worker


def test_point_ids_wrap_and_reserve_removed_points_without_renaming():
    def doc(*ids):
        return SimpleNamespace(items=[SimpleNamespace(id=key) for key in ids])

    values = SimpleNamespace(document=doc("K1", "K9999999998"), original=doc("K002"))
    snapshot = {"items": [{"id": "K0003"}]}
    decisions = {"1-0": {"item": {"id": "K4"}}, "2-1": {"ids": ["K005", "K007"]}}
    assert free_point_ids(values, snapshot, decisions, 4) == ["K9999999999", "K006", "K008", "K009"]
    values.document.items.append(SimpleNamespace(id="K9999999999"))
    assert free_point_ids(values, snapshot, decisions, 1) == ["K006"]
    del decisions["1-0"]
    assert free_point_ids(values, snapshot, decisions, 1) == ["K004"]
    assert values.document.items[0].id == "K1"
    values.document.items *= 3333
    with pytest.raises(HTTPException) as error:
        free_point_ids(values, snapshot, decisions, 2)
    assert error.value.status_code == 422


def test_evidence_matches_only_the_current_split_text():
    check = _check()
    check.pdf = b"synthetic"
    split, edit_row = list(findings(check))
    first = split["split"]["items"][0]
    proof = {
        "parent_id": split["id"],
        "page": first["page"],
        "uur": first["uur"],
        "udd": first["udd"],
        "target_sha256": grade_target(first, sha256(check.pdf).hexdigest()),
        "evidence_sha256": "0" * 64,
        "visual_grade": {
            "state": "confirmed",
            "quote": "УУР B, УДД 2",
            "pages": [{"page": first["page"], "top": 0.1, "bottom": 0.5}],
        },
    }
    check.progress["split_evidence"] = {split["key"]: [proof]}
    assert draft_findings(check, check.snapshot["items"])[0]["split_evidence"][0]["index"] == 0
    check.progress["decisions"][edit_row["key"]] = {"action": "apply"}
    working = projected_document(check)["items"]
    current = draft_findings(check, working)[0]
    assert current["split"]["items"][0]["text"] != first["text"]
    assert "split_evidence" not in current
    assert "split_evidence" in next(findings(check))


def test_list_does_not_read_pdfs_or_unrelated_drafts(expert, edit, worker, engine, session):
    linked = api._draft(expert, edit)
    other = api._draft(expert, edit)
    url = api._start(expert, edit, linked)
    check = session.get(GuidelineCheck, UUID(url.rsplit("/", 1)[1]))
    check.progress = {**check.progress, "results": {"1": []}, "split_evidence": {"unused": []}}
    session.commit()
    observed = []

    def record(conn, cur, statement, params, ctx, many):
        if statement.startswith("SELECT") and "guideline_" in statement:
            observed.append((statement, str(params)))

    event.listen(engine, "before_cursor_execute", record)
    try:
        (row,) = expert.get(api.ROOT).json()["checks"]
        assert row["pending"] == 0
        assert not any(
            "guideline_draft.payload" in sql or "guideline_check.pdf" in sql for sql, _ in observed
        )
        assert sum("guideline_check.snapshot" in sql for sql, _ in observed) == 1
        check.snapshot = deepcopy(_check().snapshot)
        check.progress = {**check.progress, "results": {"8": []}}
        session.commit()
        observed.clear()
        (row,) = expert.get(api.ROOT).json()["checks"]
        assert row["pending"] == 1
        payloads = [params for sql, params in observed if "guideline_draft.payload" in sql]
        assert len(payloads) == 1 and linked["id"] in payloads[0] and other["id"] not in payloads[0]
        assert not any("guideline_check.pdf" in sql for sql, _ in observed)
    finally:
        event.remove(engine, "before_cursor_execute", record)
