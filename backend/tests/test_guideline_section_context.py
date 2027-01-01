"""Контекст раздела в комментарии не изменяет опубликованный текст."""

from uuid import uuid4

from app.hypotheses import section_context
from app.hypotheses.import_guidelines import Guideline, edition_key, install
from app.hypotheses.section_context import section_boundaries
from app.models import GuidelineEdition

from . import test_facts_api
from .test_hypotheses import LIBRARY, _doc

client = test_facts_api.client


def test_complete_number_and_heading_required():
    first = _doc()["items"][0]
    later = {**first, "id": "K002", "section_no": "2", "section": "Длинное название"}
    for text in (
        "Текст. 2.Другое название. Продолжение.",
        "Текст. 2. Длинное название",
        "Текст. 1. Длинное название. Продолжение.",
        "Текст. 2. Длинное названиевместе. Продолжение.",
        "Как указано в разделе 2. Длинное название. Продолжение.",
    ):
        assert not section_boundaries([{**first, "comment": text}, later])
    first["comment"] = "Текст. 2.Длинное название Первый абзац."
    assert section_boundaries([first, later]) == {
        "K001": {
            "start": 6,
            "section_no": "2",
            "title": "Длинное название",
            "page": None,
        },
    }


def test_edition_boundaries_cached_and_original_text_untouched(
    client, session, monkeypatch
):
    head = "Исходный комментарий 📋."
    context = " 2. Важный раздел с продолжением Текст следующего раздела."
    doc = Guideline.model_validate(_doc(str(uuid4())))
    doc.items[0].comment = head + context
    install(session, [doc])
    session.commit()
    key = edition_key(doc)
    endpoint = LIBRARY + "/editions/" + key + "/section-boundaries"
    assert client.get(endpoint).json() == {}
    edition = session.get(GuidelineEdition, key)
    edition.original_pdf = b"synthetic"
    session.commit()
    calls = []

    def layers(data, start, end):
        calls.append((data, start, end))
        return [
            "",
            "Оглавление\n2. Важный раздел\nс продолжением....... 4\n3.Другой раздел .... 6",
        ]

    monkeypatch.setattr(section_context, "read_layers", layers)
    result = client.get(endpoint).raise_for_status().json()
    assert result["K001"]["start"] == len(head) and result["K001"]["page"] == 4
    assert client.get(endpoint).json() == result and len(calls) == 1
    edition.original_pdf = b"alternate"
    session.commit()
    assert client.get(endpoint).json() == result and len(calls) == 2
    assert client.get(LIBRARY).json()[0]["comment"] == head + context
    assert (
        client.get(LIBRARY + "/editions/" + key + "/export.json").json()["items"][0][
            "comment"
        ]
        == head + context
    )
    assert client.get(endpoint.replace(key, str(uuid4().hex))).status_code == 404
    client.cookies.clear()
    assert client.get(endpoint).status_code == 401
