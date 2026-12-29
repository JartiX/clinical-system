"""Проверка и подтверждение дополнительных правил распознавания документов."""

import csv
import io
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select, text

from ..auth.access import Database
from ..config import settings
from ..content import get_content, normalize
from ..document_rules import compile_rule, current_rules, document_matches
from ..ingest.splitters import split_consultations
from ..models import DocumentRuleVersion, VocabularyEntry
from ..terminology.exchange import digest

router = APIRouter(prefix="/api/admin/document-rules", tags=["Правила документов"])
HEADER = ["rule_id", "version", "match", "phrase", "splitter", "doc_type", "specialty", "active"]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: UUID | None = None
    version: int = Field(default=0, ge=0, strict=True)
    match: Literal["name", "text"]
    phrase: str
    splitter: Literal["paragraphs", "lines", "dated_headers"]
    doc_type: str | None = None
    specialty: str | None = None
    active: StrictBool


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Rule | str


class Confirmation(Draft):
    token: str = Field(pattern=r"^[a-f0-9]{64}$")


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule: Rule
    name: str = Field(max_length=250)
    head: str = Field(max_length=1500)


def _catalog(db):
    choices = {"document_type": {}, "specialty": {}}
    for row in db.scalars(
        select(VocabularyEntry).where(VocabularyEntry.kind.in_(choices)).order_by(VocabularyEntry.label)
    ):
        if row.kind != "document_type" or row.code not in {"unknown", "questionnaire"}:
            choices[row.kind][row.code] = row.label
    return choices


def _snapshot(row):
    return {
        "rule_id": str(row.rule_id),
        "version": row.version,
        "author": row.author,
        "created_at": row.created_at,
        **row.payload,
    }


@router.get("")
def rules(db: Database):
    rows = sorted(current_rules(db), key=lambda row: row.created_at, reverse=True)
    return {"rules": [_snapshot(row) for row in rows], **_catalog(db)}


@router.get("/export.csv")
def export(db: Database):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(HEADER)
    for row in current_rules(db):
        fields = {**_snapshot(row), "active": int(row.payload["active"])}
        writer.writerow([fields[k] for k in HEADER])
    return Response(
        stream.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="document-rules.csv"'},
    )


@router.get("/{rule_id}/history")
def history(db: Database, rule_id: UUID):
    return [
        _snapshot(row)
        for row in db.scalars(
            select(DocumentRuleVersion)
            .where(DocumentRuleVersion.rule_id == rule_id)
            .order_by(DocumentRuleVersion.version.desc())
        )
    ]


def _parse(source):
    if isinstance(source, Rule):
        yield 1, source
        return
    if len(source.encode()) > 1_000_000:
        raise HTTPException(422, "CSV превышает 1 МБ.")
    source = source.removeprefix("\ufeff")
    reader = csv.reader(
        io.StringIO(source, newline=""),
        delimiter=";" if ";" in source.partition("\n")[0] else ",",
        strict=True,
    )
    try:
        if next(reader, []) != HEADER:
            raise HTTPException(422, "Сверьте заголовок со свежей выгрузкой правил.")
        for i, raw in enumerate(reader, 1):
            if i > 500:
                raise HTTPException(422, "Разделите файл на части по 500 строк.")
            if not raw:
                continue
            data = dict(zip(HEADER, (field.strip() for field in raw), strict=True))
            for key in ("rule_id", "specialty", "doc_type"):
                data[key] = data[key] or None
            if data["active"] not in ("0", "1") or not (data["version"] or "0").isdecimal():
                raise ValueError
            yield (
                reader.line_num,
                Rule(
                    **{
                        **data,
                        "version": int(data["version"] or 0),
                        "active": data["active"] == "1",
                    }
                ),
            )
    except (csv.Error, ValueError) as exc:
        raise HTTPException(422, f"Строка {reader.line_num}. Проверьте столбцы, коды и формат CSV.") from exc


def _validate(rule, catalog):
    phrase = normalize(rule.phrase)
    if (
        len(rule.phrase) > 120
        or not rule.phrase.isprintable()
        or sum(c.isalpha() for c in phrase) < 3
        or phrase.startswith(("=", "+", "-", "@"))
        or any(c in phrase for c in ("/", "\\"))
    ):
        raise ValueError("Нужна фраза от трёх букв до 120 знаков без путей, формул и переносов.")
    if rule.splitter == "dated_headers":
        if rule.doc_type is not None or rule.specialty is not None:
            raise ValueError("Для сводного файла вид и специальность определяются по заголовкам.")
    elif rule.doc_type not in catalog["document_type"] or (
        rule.specialty is not None and rule.specialty not in catalog["specialty"]
    ):
        raise ValueError("Выберите вид документа и специальность из справочников.")
    if rule.match == "name" and phrase.endswith(
        (".txt", ".md", ".docx", ".pdf", ".doc", ".rtf", ".csv", ".xlsx")
    ):
        raise ValueError("Укажите фразу из имени без расширения файла.")
    if rule.active:
        content = get_content()
        if rule.match == "name" and content.match_file(rule.phrase):
            raise ValueError("Это имя уже обрабатывает штатное правило.")
        if rule.match == "text" and content.match_text(rule.phrase):
            raise ValueError("Этот заголовок уже обрабатывает штатное правило.")


@router.post("/trial")
def trial(db: Database, sample: Trial):
    """Проверяем только строки, без чтения файлов и сохранения примера."""
    try:
        _validate(sample.rule, _catalog(db))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    name = sample.name.strip() or "Пример.txt"
    formats = {"", ".txt", ".md", ".docx", ".pdf"}
    if settings.tika_url:
        formats.update({".doc", ".rtf"})
    if Path(name).suffix.lower() not in formats or "/" in name or "\\" in name:
        return {"matched": False, "message": "Укажите имя поддерживаемого текстового документа без пути."}
    content = get_content()
    if content.match_file(name) or split_consultations(sample.head) or content.match_text(sample.head):
        return {"matched": False, "message": "Сначала сработает штатное правило."}
    candidate = compile_rule(sample.rule.model_dump())
    if not document_matches((candidate,), name, sample.head):
        return {"matched": False, "message": "Фраза не найдена в выбранной области."}
    others = tuple(
        compile_rule(v.payload)
        for v in current_rules(db)
        if v.rule_id != sample.rule.rule_id and v.payload["active"]
    )
    if document_matches(others, name, sample.head):
        return {
            "matched": False,
            "message": "Совпадут несколько правил. Вид документа останется неопределённым.",
        }
    return {"matched": True, "message": "Пример подходит. При включённом правиле сработает выбранный разбор."}


def _plan(db, draft):
    catalog = _catalog(db)
    current = {row.rule_id: row for row in current_rules(db)}
    seen = set()
    changes = []
    count = 0
    final = {k: row.payload for k, row in current.items()}
    for line, rule in _parse(draft.source):
        count += 1
        rule.phrase = rule.phrase.strip()
        before = current.get(rule.rule_id)
        if rule.rule_id and (not before or rule.rule_id in seen):
            raise HTTPException(422, f"Строка {line}. Неизвестный или повторный идентификатор.")
        if rule.version != (before.version if before else 0):
            raise HTTPException(409, f"Строка {line}. Обновите список правил и проверьте версию.")
        seen.add(rule.rule_id)
        payload = rule.model_dump(exclude={"rule_id", "version"})
        if before and payload == before.payload:
            continue
        try:
            _validate(rule, catalog)
        except ValueError as exc:
            raise HTTPException(422, f"Строка {line}. {exc}") from exc
        final[rule.rule_id or line] = payload
        changes.append({"line": line, "before": _snapshot(before) if before else None, "after": payload})
    if not count:
        raise HTTPException(422, "В файле нет правил.")
    keys = set()
    for value in final.values():
        key = value["match"], normalize(value["phrase"])
        if key in keys:
            raise HTTPException(422, f"Фраза «{value['phrase']}» повторяется. Проверьте также архив.")
        keys.add(key)
    versions = [(str(key), row.version) for key, row in current.items()]
    token = digest([db.info["account"].id, changes, catalog, versions]) if changes else None
    return {"rows": changes, "unchanged": count - len(changes), "token": token}


@router.post("/preview")
def preview(db: Database, draft: Draft):
    return _plan(db, draft)


@router.post("/apply")
def apply(db: Database, draft: Confirmation):
    db.execute(text("LOCK TABLE document_rule_version IN SHARE ROW EXCLUSIVE MODE"))
    plan = _plan(db, draft)
    if plan["token"] != draft.token:
        raise HTTPException(409, "Правила изменились. Обновите список и проверьте изменения заново.")
    for change in plan["rows"]:
        before = change["before"]
        db.add(
            DocumentRuleVersion(
                rule_id=UUID(before["rule_id"]) if before else uuid4(),
                version=before["version"] + 1 if before else 1,
                author=db.info["actor"],
                payload=change["after"],
            )
        )
    db.flush()
    return {"saved": len(plan["rows"])}
