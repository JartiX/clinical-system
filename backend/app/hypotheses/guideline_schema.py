"""Поля, ограничения и идентичность редакции клинических рекомендаций."""

import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_BYTES = 16 * 1024 * 1024
NonEmpty = Annotated[str, Field(pattern=r"\S")]
# Явная отметка эксперта отличается и от пропущенного поля, и от ошибки чтения.
EvidenceLevel = Annotated[int, Field(strict=True, ge=1, le=5)] | Literal["not_stated"]


class Item(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str = Field(pattern=r"^K[0-9]{1,10}$")
    continues: str | None = None
    section_no: NonEmpty
    section: NonEmpty
    source_section: NonEmpty | None = None
    page: int = Field(gt=0)
    uur: Literal["A", "B", "C", "А", "В", "С"]
    udd: EvidenceLevel
    text: NonEmpty
    comment: str


class Guideline(BaseModel):
    model_config = ConfigDict(strict=True)
    id: str = Field(pattern=r"^KR[0-9]{1,12}$")
    title: NonEmpty = Field(max_length=512)
    version: NonEmpty = Field(max_length=128)
    source_file: NonEmpty = Field(max_length=256)
    pages: int = Field(gt=0)
    items: list[Item] = Field(min_length=1, max_length=10000)


def parse_document(raw: bytes, filename: str) -> Guideline:
    if len(raw) > MAX_BYTES or filename.casefold() == "test_kb.json":
        raise ValueError("Ожидается файл КР размером до 16 МиБ")
    try:
        doc = Guideline.model_validate_json(raw)
    except (ValidationError, UnicodeError):
        raise ValueError("Проверьте поля и формат КР") from None
    code = re.match(r"KR[0-9]+", filename)
    if filename.startswith("KR") and (not code or code[0] != doc.id):
        raise ValueError("Код КР не совпадает с именем файла")
    seen = set()
    for item in doc.items:
        if item.id in seen:
            raise ValueError("Повторяется номер пункта КР")
        if item.continues is not None and item.continues not in seen:
            raise ValueError("Нет предшествующего пункта КР для продолжения")
        seen.add(item.id)
    if any(item.page > doc.pages for item in doc.items):
        raise ValueError("Номер страницы превышает объём КР")
    if "\\u0000" in doc.model_dump_json():
        raise ValueError("Недопустимый символ в КР")
    return doc


def read_document(path: Path) -> Guideline:
    with path.open("rb") as stream:
        return parse_document(stream.read(MAX_BYTES + 1), path.name)


def edition_key(doc: Guideline) -> str:
    canonical = json.dumps(doc.model_dump(exclude_none=True), sort_keys=True, ensure_ascii=False)
    return f"{doc.id}:{hashlib.sha256(canonical.encode()).hexdigest()[:12]}"
