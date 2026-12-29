"""Служебные справочники. Проверка и запись используют одинаковый план изменений."""

import csv
import io
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..auth.access import Database
from ..content import normalize
from ..models import VocabularyEntry
from ..terminology.exchange import digest
from ..vocabulary import lock_vocabulary, revise, snapshot

router = APIRouter(prefix="/api/admin/reference-data", tags=["Служебные справочники"])
Kind = Literal["document_type", "specialty"]
HEADER = ["kind", "code", "label", "description", "version"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    label: str
    description: str = ""
    version: int = Field(ge=0, strict=True)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    source: Record | str


class Confirmation(Draft):
    token: str = Field(pattern=r"^[a-f0-9]{64}$")


def _entries(db, kind):
    return db.scalars(
        select(VocabularyEntry)
        .where(VocabularyEntry.kind == kind)
        .order_by(VocabularyEntry.label, VocabularyEntry.code)
    ).all()


@router.get("")
def entries(db: Database, kind: Kind):
    return [
        {"code": v.code, **snapshot(v), "history": v.attributes.get("editor", {}).get("history", [])}
        for v in _entries(db, kind)
    ]


def _formula(value: str) -> bool:
    return normalize(value).startswith(("=", "+", "-", "@"))


@router.get("/export.csv")
def export(db: Database, kind: Kind):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(HEADER)
    for v in _entries(db, kind):
        # В старой поставке могли остаться значения, похожие на формулы Excel.
        fields = [kind, v.code, v.label, v.description or "", str(snapshot(v)["version"])]
        writer.writerow(["'" + field if _formula(field) else field for field in fields])
    return Response(
        stream.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{kind}.csv"'},
    )


def _parse(draft):
    if isinstance(draft.source, Record):
        row = draft.source
        yield 1, [draft.kind, row.code, row.label, row.description, str(row.version)]
        return
    source = draft.source.removeprefix("\ufeff")
    if len(source.encode()) > 4_000_000:
        raise HTTPException(422, "CSV превышает 4 МБ.")
    stream = io.StringIO(source, newline="")
    reader = csv.reader(stream, delimiter=";" if ";" in source.partition("\n")[0] else ",", strict=True)
    try:
        header = next(reader, [])
        if header not in (HEADER, HEADER[:-1]):
            raise HTTPException(422, "Ожидаются столбцы kind, code, label, description и version.")
        count = 0
        for fields in reader:
            if not fields:
                continue
            count += 1
            if count > 1000:
                raise HTTPException(422, "Разделите файл на части по 1000 строк.")
            if len(fields) != len(header):
                raise HTTPException(422, f"Строка {reader.line_num}. Проверьте число столбцов.")
            yield reader.line_num, fields if header == HEADER else [*fields, ""]
    except csv.Error as exc:
        raise HTTPException(
            422, f"Ошибка CSV в строке {reader.line_num}. Проверьте кавычки и длину полей."
        ) from exc


def _validate(kind, fields, seen, labels, current):
    group, code, label, description, version = fields
    if group != kind:
        return "Строка относится к другому справочнику."
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,127}", code):
        return "Код должен начинаться с латинской буквы. Допустимы a–z, цифры и _ до 128 знаков."
    if code in seen:
        return "Код повторяется в файле."
    seen.add(code)
    if len(label) > 200 or len(description) > 1000 or not normalize(label):
        return "Нужна подпись до 200 знаков. Описание до 1000 знаков."
    if any(_formula(v) or not v.isprintable() for v in (label, description)):
        return "Используйте обычный текст в одну строку без формул и управляющих символов."
    if labels.get(normalize(label), code) != code:
        return "Эта подпись уже относится к другому коду."
    labels[normalize(label)] = code
    expected = current["version"] if current else 0
    if (version or "0") != str(expected):
        return (
            "Код уже существует или версия устарела. Сверьтесь со свежей выгрузкой."
            if current
            else ("Для нового кода оставьте версию пустой.")
        )


def _plan(db, draft):
    entries = {v.code: v for v in _entries(db, draft.kind)}
    labels = {normalize(v.label): v.code for v in entries.values()}
    seen = set()
    rows = []
    unchanged = 0
    errors = []
    for line, raw in _parse(draft):
        fields = [v.strip() for v in raw]
        _, code, label, description, _ = fields
        entry = entries.get(code)
        current = snapshot(entry) if entry else None
        problem = _validate(draft.kind, fields, seen, labels, current)
        if problem:
            errors.append(f"Строка {line}. {problem}")
            continue
        if entry and (entry.label, entry.description) == (label, description or None):
            unchanged += 1
            continue
        rows.append(
            {
                "line": line,
                "code": code,
                "label": label,
                "description": description or None,
                "before": current,
            }
        )
    if not seen and not errors:
        errors.append("Файл не содержит записей.")
    token = digest([db.info["account"].id, draft.kind, rows]) if rows and not errors else None
    return {"rows": rows, "errors": errors, "token": token, "unchanged": unchanged}, entries


@router.post("/preview")
def preview(db: Database, draft: Draft):
    return _plan(db, draft)[0]


@router.post("/apply")
def apply(db: Database, draft: Confirmation):
    lock_vocabulary(db)
    plan, entries = _plan(db, draft)
    if plan["token"] != draft.token:
        raise HTTPException(409, "Данные изменились. Обновите список и проверьте правку заново.")
    for row in plan["rows"]:
        entry = entries.get(row["code"])
        if entry is None:
            entry = VocabularyEntry(kind=draft.kind, code=row["code"], attributes={})
            db.add(entry)
        revise(entry, row["label"], row["description"], db.info["actor"])
    db.flush()
    return {"saved": len(plan["rows"])}
