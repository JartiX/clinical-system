"""Порядок предложений не меняет точности привязки цитат к документу."""

from types import SimpleNamespace

import pytest

from app.extraction.model import _validate_window
from app.extraction.windows import Window

from .test_language_discovery import _hit, _scan


def test_reverse_order_still_requires_exact_unique_quotes():
    first = "Утром руки ходуном ходят"
    second = "По вечерам звенит в ушах"
    text = first + ". " + second + "."
    a = _hit("symptom", first, "Тремор", alias_candidate="руки ходуном ходят")
    b = _hit("symptom", second, "звенит в ушах", new_term="звенит в ушах")
    direct, rejected = _scan(text, a, b)
    reverse, discarded = _scan(text, b, a)
    assert rejected == discarded == 0
    assert len(direct) == len(reverse) == 2
    assert sorted(reverse, key=lambda x: x["start"]) == direct
    assert {text[item["start"]:item["end"]] for item in reverse if item["review_reason"]} == {first, second}


@pytest.mark.parametrize("reason", ["altered", "repeated", "outside", "blocked", "negation", "question"])
def test_literal_alignment_does_not_bypass_context_or_visibility(reason):
    quote = "По вечерам звенит в ушах"
    text = quote + "."
    if reason == "altered":
        text = text.replace("вечерам", "утрам")
    elif reason == "repeated":
        text += " " + quote + "."
    elif reason == "negation":
        text = "Неверно, что " + text
    elif reason == "question":
        text = quote + "?"
    end = len(quote) - 1 if reason == "outside" else len(quote) if reason == "repeated" else len(text)
    blocked = [(0, 1)] if reason == "blocked" else []
    doc = SimpleNamespace(text=text, doc_type="interview_transcript", doc_date=None)
    item = _hit("symptom", quote, "звенит в ушах", new_term="звенит в ушах")
    hit = SimpleNamespace(
        extraction_text=quote, extraction_class="symptom", attributes=item["symptom_attributes"],
        char_interval=None, alignment_status=None,
    )
    assert _validate_window(doc, Window(0, 0, end), [hit], [], blocked, []) == ([], 1)
