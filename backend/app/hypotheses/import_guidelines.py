"""Загрузка редакций КР из файла JSON или подкаталога kb архива ZIP."""

import argparse
import csv
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import GuidelineEdition, GuidelinePublication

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


def read_guidelines(path: Path) -> list[Guideline]:
    if path.suffix.lower() == ".csv":
        from .guideline_exchange import parse_csv

        with path.open("rb") as stream:
            return [parse_csv(stream.read(MAX_BYTES + 1))]
    if path.suffix.lower() == ".json":
        with path.open("rb") as stream:
            return [parse_document(stream.read(MAX_BYTES + 1), path.name)]
    docs = []
    with ZipFile(path) as archive:
        remaining = MAX_BYTES
        for info in archive.infolist():
            name = PurePosixPath(info.filename)
            if name.parent.name != "kb" or not re.fullmatch(r"KR[0-9]+[^/]*\.json", name.name):
                continue
            remaining -= info.file_size
            if remaining < 0:
                raise ValueError("Общий размер файлов КР превышает 16 МиБ")
            docs.append(parse_document(archive.read(info), name.name))
    if not docs or len({doc.id for doc in docs}) != len(docs):
        raise ValueError("Ожидается по одному файлу kb/KR*.json на рекомендацию")
    return docs


def import_guidelines(db: Session, path: Path) -> int:
    return install(db, read_guidelines(path))


def seed_guidelines(db: Session, directory: Path) -> int:
    """Заполнить пустую библиотеку, не откатывая редакции, обновлённые экспертами."""
    db.execute(text("LOCK TABLE guideline_edition IN SHARE ROW EXCLUSIVE MODE"))
    for existing in db.scalars(select(GuidelineEdition).where(GuidelineEdition.display_titles.is_(None))):
        existing.display_titles = initial_titles(existing)
    db.flush()
    paths = sorted(directory.glob("KR*.json"))
    incoming = [doc for path in paths for doc in read_guidelines(path)]
    if not incoming:
        return 0
    if len({doc.id for doc in incoming}) != len(incoming):
        raise ValueError("Для начальной загрузки оставьте одну редакцию каждой рекомендации")
    known = set(db.scalars(select(GuidelineEdition.guideline_id)))
    count = install(db, [doc for doc in incoming if doc.id not in known], kind="initial")
    # Берём только соседний файл комплекта. Поле source_file из разметки не является путём.
    for path, doc in zip(paths, incoming, strict=True):
        source = path.with_suffix(".pdf")
        if not source.is_file() or source.is_symlink():
            continue
        edition = db.get(GuidelineEdition, edition_key(doc))
        if edition is None or edition.original_pdf is not None:
            continue
        from .printed_pages import check_pdf

        with source.open("rb") as stream:
            pdf = stream.read(MAX_BYTES + 1)
        check_pdf(pdf, doc.pages)
        edition.original_pdf = pdf
    return count


def initial_titles(edition: GuidelineEdition) -> dict[str, str]:
    """Первоначальные исправления заголовков применяются к точному исходнику один раз."""
    path = settings.content_dir / "guideline_section_titles.csv"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if set(rows.fieldnames or ()) != {"edition", "section_no", "source", "title"}:
            raise ValueError("Проверьте заголовок таблицы исходных исправлений.")
        titles = {}
        for row in rows:
            if row["edition"] != edition.id:
                continue
            key = row["section_no"], row["source"]
            if key in titles or not row["title"] or not row["title"].strip():
                raise ValueError("Повторный или пустой заголовок в таблице исходных исправлений.")
            titles[key] = row["title"]
    return {
        item.get("item_id", item["id"]): titles[(item["section_no"], item["section"])]
        for item in edition.items
        if (item["section_no"], item["section"]) in titles
    }


def edition_key(doc: Guideline) -> str:
    canonical = json.dumps(doc.model_dump(exclude_none=True), sort_keys=True, ensure_ascii=False)
    return f"{doc.id}:{hashlib.sha256(canonical.encode()).hexdigest()[:12]}"


def install(db: Session, docs: list[Guideline], *, kind="import", reason: str | None = None) -> int:
    # Смена редакции атомарна для всего архива. Ранее выданные ссылки остаются проверяемыми.
    db.execute(text("LOCK TABLE guideline_edition IN SHARE ROW EXCLUSIVE MODE"))
    for doc in docs:
        key = edition_key(doc)
        digest = key.split(":")[1]
        metadata = doc.model_dump(exclude={"id", "items"})
        items = [
            dict(
                **metadata,
                guideline_id=doc.id,
                item_id=item.id,
                id=f"{doc.id}:{item.id}:{digest}",
                **item.model_dump(exclude={"id"}, exclude_none=True),
            )
            for item in doc.items
        ]
        edition = db.get(GuidelineEdition, key)
        if edition and edition.items != items:
            raise ValueError("Конфликт идентификаторов редакций КР")
        if edition and edition.is_current:
            continue
        db.execute(
            update(GuidelineEdition)
            .where(GuidelineEdition.guideline_id == doc.id, GuidelineEdition.is_current)
            .values(is_current=False)
        )
        if edition:
            edition.is_current = True
        else:
            edition = GuidelineEdition(id=key, guideline_id=doc.id, items=items, is_current=True)
            edition.display_titles = initial_titles(edition)
            db.add(edition)
        db.flush()
        number = db.scalar(
            select(func.max(GuidelinePublication.number)).where(GuidelinePublication.guideline_id == doc.id)
        )
        publication = GuidelinePublication(
            guideline_id=doc.id, edition_id=key, number=(number or 0) + 1, kind=kind,
            author=db.info.get("actor"), reason=reason, created_at=datetime.now(UTC)
        )
        db.add(publication)
        db.flush()
        db.info["object_id"] = publication.id
    db.flush()
    return sum(len(doc.items) for doc in docs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        with SessionLocal.begin() as db:
            total = import_guidelines(db, args.path)
    except (ValueError, BadZipFile, OSError, RuntimeError) as exc:
        parser.error(str(exc))
    print(f"Обработано пунктов КР: {total}")


if __name__ == "__main__":
    main()
