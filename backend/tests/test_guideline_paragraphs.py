"""Контекст раздела, не являющийся комментарием к рекомендации."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.hypotheses import checks, comparison, paragraphs, section_context
from app.hypotheses.import_guidelines import Guideline
from app.hypotheses.pdf import inspect_pdf
from app.hypotheses.section_context import passage_boundaries, point_comment
from app.models import GuidelineEdition

from . import test_suggestions as suggestions
from .test_guideline_pdf import _pdf
from .test_guideline_splitting import FIRST, GRADES, NOTE, _check

client = suggestions.client
decision = suggestions.decision
proxy = suggestions.proxy

REFERENCE = "Режим наблюдения см. раздел 2.3 «Общие правила»."
TAIL = "Самостоятельное пояснение к разделу."


def test_import_preserves_reference_and_full_heading():
    data = _pdf(
        "Оглавление\n1. Общие правила ведения\nдокументации. .... 2\n2. Сверка ..... 3",
        f"1. Общие правила ведения\nдокументации.\n• Первый пункт. УУР А, УДД 2.\n{REFERENCE}\n"
        "• Второй пункт. УУР С, УДД 3.\nКомментарий: Осторожно см. раздел 2.3.",
    )
    _, points, issues = inspect_pdf(data)
    first, second = points
    assert not issues and first["section"] == "Общие правила ведения документации."
    assert first["comment"] == REFERENCE
    boundaries = passage_boundaries(points, data)
    assert boundaries[first["id"]]["start"] == 0
    assert point_comment(first, boundaries) == ""
    assert second["comment"] == "Осторожно см. раздел 2.3."


def test_damaged_symbols_require_review_without_guessing_a_replacement():
    body = "• Для проверки выбран образец с кодом АБ1вг."
    _, (item,), (warning,) = inspect_pdf(_pdf(f"1. Тема\n{body} УУР В, УДД 3."))
    assert item["text"] == body
    assert warning["page"] == 1 and warning["reason"] == "source" and "АБ1вг" in warning["quote"]


@pytest.mark.parametrize("label", ["Комментарий:", "Комментарии.", "Комментарий;", "Комментарий —"])
def test_label_does_not_consume_sign(label):
    _, (item,), _ = inspect_pdf(_pdf(f"1. Тема\n• Пункт. УУР В, УДД 3.\n{label} -1 балл."))
    assert item["comment"] == "-1 балл."


def test_proven_paragraph_after_comment_is_not_a_new_edit(monkeypatch):
    item = _check().snapshot["items"][0]
    item.update(page=1, text="Проверить первый источник.", comment="Комментарий: Уточнить ссылку.")
    following = {**item, "id": "K103", "text": "Проверить вторую запись.", "comment": ""}
    layer = f"• {item['text']} УУР С, УДД 4.\n{item['comment']}\n{TAIL}\n• {following['text']} УУР С, УДД 4."
    snapshot = {"items": [item, following]}
    progress = {"results": {"1": []}, "decisions": {}}
    without_font = checks.check_structure(snapshot, [layer], progress)
    assert without_font["results"]["1"][0]["reason"] == "boundary" and "observations" not in without_font
    monkeypatch.setattr(paragraphs, "transitions", lambda data: {paragraphs._anchor(TAIL): {1}})
    verified = checks.check_structure(snapshot, [layer], progress, pdf=b"source")
    assert verified["observations"]["1-0"]["reason"] == "outside"
    assert verified["decisions"] == {}
    assert checks.check_structure(snapshot, [layer], verified, pdf=b"source") == verified


def test_font_change_is_bound_to_matching_text_and_not_the_previous_length(monkeypatch):
    source = f"Описание важного условия.\r\n{TAIL}"
    layer = SimpleNamespace(
        get_text_range=lambda: source, count_chars=lambda: len(source), close=lambda: None
    )
    page = SimpleNamespace(get_textpage=lambda: layer, close=lambda: None)
    monkeypatch.setattr(paragraphs, "_italic", lambda text, i: i < source.index(TAIL))
    marks = paragraphs._transitions([page])
    assert paragraphs.context_start(source, 1, marks) == (source.index("\r"), 1)
    assert not paragraphs.context_start("Другой комментарий.", 1, marks)
    assert not paragraphs.context_start(source, 2, marks)
    assert not paragraphs.context_start(source + " " + TAIL, 1, marks)
    monkeypatch.setattr(section_context, "transitions", lambda data: marks)
    item = {"id": "K001", "page": 1, "section_no": "1", "section": "Первая тема", "comment": source}
    old = passage_boundaries([item], None)
    item["comment"] = "Исправлено. " + source
    updated = passage_boundaries([item], None)
    assert updated["K001"]["start"] == old["K001"]["start"] + len("Исправлено. ")
    assert updated["K001"]["kind"] == "context" and updated["K001"]["anchor"] == TAIL
    assert point_comment(item, updated) == "Исправлено. Описание важного условия."
    assert item["comment"].endswith(TAIL)
    monkeypatch.setattr(paragraphs, "_italic", lambda text, i: False)
    assert not paragraphs._transitions([page])


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_split_keeps_context_on_its_own_page_in_either_order(monkeypatch, order):
    check = _check()
    item = check.snapshot["items"][0]
    item["comment"] = (
        f"{NOTE} {FIRST} {GRADES} Комментарий: Пример. {TAIL} " + item["comment"].split(GRADES)[1]
    )
    check.progress["continuations"] = {"K102": 9}
    monkeypatch.setattr(section_context, "transitions", lambda data: {paragraphs._anchor(TAIL): {9}})
    rows = list(checks.findings(check))
    for index in order:
        check.progress["decisions"][rows[index]["key"]] = {"action": "apply", "ids": ["K103", "K104"]}
    after = checks.projected_document(check)["items"]
    boundaries, spans = checks.passage_metadata(check, after)
    assert spans == {"K103": 9}
    assert point_comment(after[1], boundaries) == "Комментарий: Пример."
    assert after[1]["comment"].endswith(TAIL)
    assert checks.passage_metadata(check, [item])[1] == {"K102": 9}


def test_context_not_sent_as_comment_for_proofreading(monkeypatch):
    doc = deepcopy(_check().snapshot)
    doc["pages"] = 1
    doc["items"][0].update(page=1, comment=REFERENCE)
    monkeypatch.setattr(comparison, "render_page", lambda data, page: (b"image", "Печатный текст"))
    prompts = []

    def complete(prompt, **kwargs):
        prompts.append(prompt)
        return json.dumps(
            {
                "items": [{"id": "K102", "visible": True}],
                "suggestions": [],
                "needs_review": False,
            }
        )

    gateway = SimpleNamespace(route=SimpleNamespace(local=True), complete=complete)
    comparison.compare_page(b"fake", 1, doc, gateway)
    assert "Режим наблюдения" not in prompts[0]
    assert Guideline.model_validate(doc).items[0].comment == REFERENCE


def test_suggestion_does_not_send_section_text(client, proxy, session):
    edition = session.scalar(select(GuidelineEdition))
    item = edition.items[0]
    edition.items = [{**item, "comment": REFERENCE}]
    session.commit()
    result = client.post(suggestions.URL, json=proxy.body)
    result.raise_for_status()
    (prompt,) = proxy.prompts
    assert "Режим наблюдения" not in prompt
    assert session.get(GuidelineEdition, edition.id).items[0]["comment"] == REFERENCE
