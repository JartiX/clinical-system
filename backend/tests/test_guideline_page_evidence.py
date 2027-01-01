"""Локальная сверка ответов вычитки с полями и листами исходного документа."""

import json
from types import SimpleNamespace

import pytest

from app.hypotheses import comparison, passage_sources
from app.hypotheses.proofreading import Passage, validate_reply
from app.hypotheses.reconciliation import check_structure

TEXT = "• Рекомендуется выполнить проверку по источнику."
INTRO = "Комментарий начинается на первом листе."
MIDDLE = "Пояснение продолжается на следующей странице без изменения исходного смысла."
END = "Финальная часть пояснения напечатана на третьем листе."
LAYERS = [f"{TEXT}\nУУР B (УДД 2).\nКомментарий: {INTRO}", MIDDLE, END]
ITEM = {
    "id": "K007",
    "page": 1,
    "section": "Пример",
    "section_no": "1",
    "text": TEXT,
    "comment": f"{INTRO} {MIDDLE} {END}",
    "uur": "B",
    "udd": 2,
}


def _reply(*suggestions, **options):
    return json.dumps(
        {
            "items": [{"id": ITEM["id"], "visible": True}],
            "suggestions": [{"id": ITEM["id"], **edit} for edit in suggestions],
            "needs_review": False,
            **options,
        }
    )


def test_missing_grade_never_becomes_a_neighbors_number():
    item = {**ITEM, "udd": "not_stated"}
    answer = _reply({"field": "udd", "before": "not_stated", "after": "5"})
    (issue,) = comparison.page_findings(answer, {"items": [item]}, 1, TEXT + "\nУУР B (УДД).", "", {}, False)
    assert issue["kind"] == "page" and issue["id"] == item["id"] and issue["reason"] == "metadata"
    assert issue["visual_grade"]["state"] == "unclear" and issue["review_suggestions"][0]["after"] == "5"


def test_malformed_notations_share_only_unchanged_id():
    prefix = "Указаны обозначения для опыта 1§М в образце А-3"
    label = "А-3 (Нитап тти по бе Б а е п с у У1гиз Н1У 3) по тексту"
    replacement = "А-3 (Human immunodeficiency virus HIV 3) по тексту"
    body = prefix + label[3:] + ". " + prefix[:-1] + "4."
    item = Passage(id=ITEM["id"], text=body, section=ITEM["section"], comment="")
    result = validate_reply(
        _reply(
            {"field": "text", "before": prefix, "after": prefix.replace("1§М", "XYZ")},
            {"field": "text", "before": label, "after": replacement},
        ),
        [item],
    )
    a, b = result["suggestions"]
    assert a["visual"] and b["visual"] and a["end"] == b["start"]
    assert a["before"] + b["before"] == prefix + label[3:]
    assert a["after"] + b["after"] == prefix.replace("1§М", "XYZ") + replacement[3:]
    assert body.count(a["before"]) == body.count(b["before"]) == 1
    for mistake in (replacement.replace("3)", "8)"), replacement.replace("по тексту", "не по тексту")):
        rejected = validate_reply(_reply({"field": "text", "before": label, "after": mistake}), [item])
        assert not rejected["suggestions"]


def test_distant_ordinary_word_can_be_rejected_without_losing_ocr_edit():
    left = "Сначала проверяют наименование КиЩееПз по разделу справочника."
    right = " Затем сверяют расположение в печатной таблице исслледований."
    body = left + right
    fixed = body.replace("КиЩееПз", "Rutgeerts").replace("исслледований", "исследований")
    answer = _reply({"field": "text", "before": body, "after": fixed})
    a, b = comparison.page_findings(answer, {"items": [{**ITEM, "text": body}]}, 1, body, "", {}, False)
    assert a["end"] == b["start"] and a["after"] + b["after"] == fixed
    assert a["after"] + b["before"] == body.replace("КиЩееПз", "Rutgeerts")


def test_three_sheets_are_linked_but_only_visible_text_is_sent(monkeypatch):
    monkeypatch.setattr(passage_sources, "read_layers", lambda data, start, end: LAYERS[start - 1 : end])
    monkeypatch.setattr(comparison, "read_layers", passage_sources.read_layers)
    monkeypatch.setattr(comparison, "render_page", lambda data, page: (bytes([page]), LAYERS[page - 1]))
    doc = {"items": [ITEM], "pages": 3}
    assert passage_sources.source_metadata(doc, b"%PDF-checked")["continuations"] == {"K007": 3}

    def complete(prompt, **images):
        assert "comment_continues_to" in prompt
        assert MIDDLE in prompt and END not in prompt
        assert images == {"page_image": b"\x01", "next_image": b"\x02"}
        return _reply()

    gateway = SimpleNamespace(route=SimpleNamespace(local=True), complete=complete)
    evidence = {}
    assert not comparison.compare_page(b"%PDF-checked", 1, doc, gateway, evidence=evidence)
    assert evidence["continuations"] == {"K007": 3} and ITEM["comment"].endswith(END)


@pytest.mark.parametrize("reason", ["missing", "mismatch", "boundary", "unreadable"])
def test_link_requires_complete_matching_fields_and_does_not_hide_unreadability(reason):
    progress = {"results": {"1": [{"kind": "page", "reason": reason, "quote": MIDDLE}]}, "decisions": {}}
    snapshot = {"items": [ITEM]}
    checked = check_structure(snapshot, LAYERS, progress)
    assert checked["results"]["1"][0]["end_page"] == 3
    assert ("observations" in checked) == (reason != "unreadable")
    for bad in (
        [LAYERS[0], "", END],
        [LAYERS[0], MIDDLE, END + "\n" + ITEM["comment"]],
        [LAYERS[0].replace("УДД 2", "УДД 3"), MIDDLE, END],
    ):
        assert not passage_sources.long_comments([ITEM], 1, bad)
        assert not check_structure(snapshot, bad, progress).get("observations")
    assert progress["results"]["1"][0].get("end_page") is None
