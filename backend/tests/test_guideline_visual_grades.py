"""Спорные подписи: второй запрос не содержит предполагаемого ответа."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.hypotheses import checks, comparison, grade_images, grade_review
from app.hypotheses.grade_images import GradeArea
from app.model_gateway import GatewayError

BODY = "Сначала проверяют исходный пример в таблице [17]."
ITEM = {
    "id": "K017",
    "text": BODY,
    "section": "Раздел",
    "section_no": "2",
    "page": 1,
    "comment": "",
    "uur": "B",
    "udd": "not_stated",
}
GRADE = "Уровень убедительности рекомендации В (уровень достоверности доказательств"


def _simulate(monkeypatch, second, *, after="4", printed=None, permitted=True, crop=True):
    images = []
    calls = []
    point = {"id": ITEM["id"], "visible": True}

    def complete(prompt, *, page_image, next_image):
        calls.append({})
        images.append(page_image)
        if len(images) == 1:
            edits = (
                [{"id": ITEM["id"], "field": "udd", "before": "not_stated", "after": after}] if after else []
            )
            return json.dumps({"items": [point], "suggestions": edits, "needs_review": False})
        assert "not_stated" not in prompt and BODY not in prompt
        assert next_image is None
        if isinstance(second, Exception):
            raise second
        return json.dumps({"items": [point], "suggestions": [], "needs_review": False, "quote": second})

    monkeypatch.setattr(
        comparison, "render_page", lambda data, n: (b"source", "" if not crop else BODY + "\n" + GRADE + ").")
    )
    if crop:
        area = GradeArea([{"page": 1, "top": 0.2, "bottom": 0.7}], [b"target"], printed or {})
        monkeypatch.setattr(grade_review, "grade_area", lambda *_: area)
    gateway = SimpleNamespace(complete=complete, route=SimpleNamespace(local=True), calls=calls)
    rows = comparison.compare_page(
        b"fake", 1, {"items": [ITEM], "pages": 1}, gateway, permitted=lambda: permitted
    )
    if len(calls) == 2:
        assert calls[-1]["purpose"] == "grade_review"
    return rows, images


@pytest.mark.parametrize("number", ["1", "2", "3", "4", "5"])
def test_readable_image_overrides_missing_text_layer_only_after_independent_confirmation(monkeypatch, number):
    rows, images = _simulate(monkeypatch, f"{BODY} || {GRADE} – {number}).", after=number)
    (row,) = rows
    assert images == [b"source", b"target"]
    assert row["kind"] == "edit" and row["before"] == "not_stated" and row["after"] == number
    assert row["visual_grade"]["state"] == "confirmed" and row["visual"]
    assert row["visual_grade"]["pages"] == [{"page": 1, "top": 0.2, "bottom": 0.7}]


def test_empty_signature_does_not_inherit_value_from_next_record(monkeypatch):
    rows, images = _simulate(monkeypatch, f"{BODY} || {GRADE}).")
    (issue,) = rows
    assert len(images) == 2 and issue["kind"] == "page" and issue["reason"] == "source"
    assert issue["visual_grade"]["state"] == "empty" and "review_suggestions" not in issue
    snapshot = {"items": [ITEM]}
    progress = {"results": {"1": rows}, "decisions": {}}
    check = SimpleNamespace(snapshot=snapshot, progress=progress, published_id=None)
    (note,) = checks.findings(check)
    assert note["observation"]["reason"] == "source" and not checks.awaiting_decision(note)
    assert not progress["decisions"] and checks.projected_document(check) == snapshot
    assert "observation" not in rows[0]
    check.progress["decisions"][note["key"]] = {"action": "reviewed", "actor": "Эксперт"}
    (saved,) = checks.findings(check)
    assert saved["key"] == note["key"] and saved["decision"] and "observation" not in saved
    del check.progress["decisions"][note["key"]]
    for fields in ({"udd": 2}, {"uur": "A"}, {"page": 2}):
        check.snapshot = {"items": [{**ITEM, **fields}]}
        assert checks.awaiting_decision(next(checks.findings(check)))


def test_full_scan_without_coordinates_can_confirm_the_exact_signature(monkeypatch):
    rows, images = _simulate(monkeypatch, f"{BODY} || {GRADE} 4).", crop=False)
    (row,) = rows
    assert images == [b"source", b"source"] and row["kind"] == "edit" and row["after"] == "4"
    assert row["visual_grade"]["state"] == "confirmed"
    assert row["visual_grade"]["pages"] == [{"page": 1, "top": 0.0, "bottom": 1.0}]


@pytest.mark.parametrize(
    "answer",
    [
        "У другого пункта нет этой цитаты. || УУР B, УДД 4.",
        f"{BODY} || {GRADE} 3).",
        f"{BODY} || {GRADE}). УУР B, УДД 4.",
        f"{BODY} || УУР А, УДД 4.",
        GatewayError("unavailable"),
        None,
    ],
)
def test_ambiguous_signature_retains_original_proposal_with_page(monkeypatch, answer):
    rows, images = _simulate(monkeypatch, answer, crop=False)
    (row,) = rows
    assert images == [b"source", b"source"]
    assert row["kind"] == "page" and row["visual_grade"]["state"] == "unclear"
    assert row["visual_grade"]["pages"] == [{"page": 1, "top": 0.0, "bottom": 1.0}]
    assert row["review_suggestions"][0]["after"] == "4" and row["id"] == ITEM["id"]


def test_no_repeat_when_unchanged_supported_by_layer_or_paused(monkeypatch):
    assert _simulate(monkeypatch, None, after=None) == ([], [b"source"])
    rows, images = _simulate(monkeypatch, None, printed={"uur": "B", "udd": "4"})
    assert len(images) == 1 and rows[0]["kind"] == "edit"
    rows, images = _simulate(monkeypatch, None, permitted=False)
    assert len(images) == 1 and rows[0]["visual_grade"]["state"] == "unclear"


def test_worker_keeps_price_of_each_call_and_does_not_repeat_failed_confirmation(monkeypatch):
    stored = []
    route = SimpleNamespace(local=True)
    check = SimpleNamespace(
        status="running",
        published_id=None,
        updated_at=datetime.now(UTC),
        pages=1,
        progress={"attempt": "one", "inflight": 1, "results": {}, "failures": {}, "decisions": {}},
    )
    db = SimpleNamespace(get=lambda *_, **kwargs: check, add=stored.append)
    factory = SimpleNamespace(begin=lambda: nullcontext(db))
    snapshot = {"pages": 1, "items": [ITEM]}
    monkeypatch.setattr(
        checks,
        "_claim",
        lambda _: (
            ("test", 1, "one", b"fake", snapshot, "Эксперт", route, None, False)
            if checks.remaining(check)
            else None
        ),
    )
    monkeypatch.setattr(checks, "_permitted", lambda *_: None)
    monkeypatch.setattr(checks, "route_for", lambda *_: route)
    monkeypatch.setattr(comparison, "render_page", lambda *_: (b"source", BODY))
    monkeypatch.setattr(checks, "read_layers", lambda *_: [BODY])

    def complete(self, prompt, **kwargs):
        self.calls.append({"class": "guideline", "status": "failed", "cost_usd": "0.001"})
        if len(self.calls) > 1:
            raise GatewayError("unavailable")
        self.calls[0]["status"] = "ok"
        return json.dumps(
            {
                "items": [{"id": ITEM["id"], "visible": True}],
                "suggestions": [{"id": ITEM["id"], "field": "udd", "before": "not_stated", "after": "3"}],
                "needs_review": False,
            }
        )

    monkeypatch.setattr(checks.Gateway, "complete", complete)
    assert checks.run_next(factory)
    assert check.status == "completed" and not checks.run_next(factory)
    (row,) = check.progress["results"]["1"]
    assert row["visual_grade"]["state"] == "unclear" and row["review_suggestions"][0]["after"] == "3"
    assert [entry.metrics["status"] for entry in stored] == ["ok", "failed"]
    assert stored[1].metrics["purpose"] == "grade_review"
    assert [entry.metrics["cost_usd"] for entry in stored] == ["0.001", "0.001"]


def test_crop_keeps_separately_printed_digit_and_excludes_next_point(monkeypatch):
    text = f"{BODY}\n{GRADE}\n— 3).\nСледующий пункт.\nУУР B (УДД 5)."

    def box(offset):
        bottom = 85 - 15 * text[:offset].count("\n")
        return 2, bottom, 40, bottom + 5

    layer = SimpleNamespace(
        get_text_range=lambda: text, count_chars=lambda: len(text), get_charbox=box, close=lambda: None
    )
    page = SimpleNamespace(
        get_textpage=lambda: layer, get_rotation=lambda: 0, get_height=lambda: 100, close=lambda: None
    )
    monkeypatch.setattr(grade_images.pdfium, "PdfDocument", lambda _: nullcontext([page]))
    monkeypatch.setattr(grade_images, "_crop", lambda *args: b"cropped")
    area = grade_images.grade_area(b"test", 1, [b"original"], BODY)
    assert area.printed == {"uur": "B", "udd": "3"} and area.images == [b"cropped"]
    assert 0.45 < area.pages[0]["bottom"] < 0.55
