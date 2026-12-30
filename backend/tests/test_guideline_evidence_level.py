"""Подтверждённое отсутствие УДД в подлиннике и совместимость редакций."""

import json

import pytest

from app.hypotheses.guideline_exchange import export_csv, parse_csv
from app.hypotheses.import_guidelines import edition_key, parse_document
from app.hypotheses.suggestions import prepare

from . import test_editorial_flow
from .test_editorial_flow import EDITIONS, IMPORT, LIBRARY, _preview

client = test_editorial_flow.client
expert = test_editorial_flow.expert


def _document(level=5):
    base = {"section_no": "1", "section": "Пример", "comment": ""}
    return {
        "id": "KR123",
        "title": "Проверка уровней",
        "version": "Учебная",
        "source_file": "example.pdf",
        "pages": 2,
        "items": [
            dict(base, id="K001", page=1, uur="A", udd=3, text="Первый пункт"),
            dict(
                base,
                id="K002",
                page=2,
                uur="B",
                udd=level,
                text="Продолжение",
                comment="Пояснение",
                continues="K001",
            ),
        ],
    }


def _parse(payload):
    return parse_document(json.dumps(payload).encode(), "KR123.json")


def test_numeric_document_keeps_its_previous_key():
    doc = _parse(_document())
    # Ключ получен до расширения типа поля УДД на той же вымышленной редакции.
    assert edition_key(doc) == "KR123:c89d763c2d80"
    assert parse_csv(export_csv(doc)) == doc
    assert doc.model_dump(exclude_none=True) == _document()
    assert edition_key(_parse(_document("not_stated"))) != edition_key(doc)


@pytest.mark.parametrize(
    "invalid", [0, 6, -1, 2.5, True, None, "", " ", "3", "unknown", "not_stated "]
)
def test_json_requires_explicit_value(invalid):
    with pytest.raises(ValueError):
        _parse(_document(invalid))
    missing = _document()
    del missing["items"][1]["udd"]
    with pytest.raises(ValueError):
        _parse(missing)


@pytest.mark.parametrize(
    "invalid",
    [b"", b" ", b"null", b"0", b"6", b"-1", b"2.5", b"unknown", b"not_stated1"],
)
def test_invalid_csv_does_not_infer_missing_level(invalid):
    csv = export_csv(_parse(_document("not_stated")))
    with pytest.raises(ValueError, match="УДД"):
        parse_csv(csv.replace(b"not_stated", invalid))


def test_csv_json_publication_and_hypothesis_preserve_absent_level(expert):
    doc = _parse(_document("not_stated"))
    preview = _preview(expert, export_csv(doc)).raise_for_status().json()
    body = {
        **preview,
        "kind": "import",
        "verified": True,
        "reason": "Сверено с оригиналом",
    }
    unconfirmed = expert.post(IMPORT, json=body)
    assert unconfirmed.status_code == 422 and "УДД" in unconfirmed.json()["detail"]
    for flag in (False, None, "true", 1):
        assert expert.post(IMPORT, json={**body, "confirm_not_stated": flag}).status_code == 422
    for value in (None, 0, 6, ""):
        bad = {**body, "confirm_not_stated": True, "document": _document(value)}
        assert expert.post(IMPORT, json=bad).status_code == 422
    assert not expert.get(LIBRARY).json()
    expert.post(IMPORT, json={**body, "confirm_not_stated": True}).raise_for_status()
    items = expert.get(LIBRARY).raise_for_status().json()
    by_id = {i["item_id"]: i for i in items}
    assert by_id["K001"]["udd"] == 3
    assert by_id["K002"]["udd"] == "not_stated" and by_id["K002"]["continues"] == "K001"
    prompt, _ = prepare({}, {"G1": by_id["K002"]})
    assert '"udd": "not_stated"' in prompt
    base = EDITIONS + edition_key(doc)
    assert parse_csv(expert.get(base + "/export.csv").raise_for_status().content) == doc
    assert expert.get(base + "/export.json").raise_for_status().json() == _document(
        "not_stated"
    )
