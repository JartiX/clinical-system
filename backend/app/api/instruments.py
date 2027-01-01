"""Вычитка, публикация и перенос таблиц одного опросника."""

import csv
import hashlib
import io
import json
from itertools import zip_longest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from pydantic import Field, ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import get_session
from ..ingest.delimited import read_rows
from ..instruments import (
    Questionnaire,
    Schema,
    check_definition,
    current_editions,
    loinc,
    originals,
    score_max,
)
from ..models import AuditEvent, InstrumentEdition

router = APIRouter(prefix="/api/instruments", tags=["Содержание опросников"])
Database = Annotated[Session, Depends(get_session)]
HEADER = ["code", "name", "scoring", "item_no", "text", "label", "score"]
LIMIT = 4 * 1024 * 1024


class Draft(Schema):
    payload: Questionnaire
    base_version: int = Field(ge=0, le=2**31 - 2)
    reason: str = Field(default="", max_length=500, pattern=r"^[^\x00]*$")


class Approval(Draft):
    verified: bool
    preview_token: str = Field(pattern=r"^[a-f0-9]{64}$")


def _expert(db: Database):
    if db.info["account"].role != "expert":
        raise HTTPException(403, "Для изменения опросников нужны права эксперта")


def _meta(row: InstrumentEdition):
    return {
        "version": row.version,
        "author": row.author,
        "created_at": row.created_at,
        "reason": row.reason,
    }


def _flags(form, origin):
    defaults = (origin.defaults if origin else None) or {}
    return {
        "standard_name": origin.payload["name"] if defaults else None,
        "standard_code": defaults.get("loinc_total"),
        "standard_score_max": score_max(origin.payload) if defaults else None,
        "consultation_threshold": defaults.get("consultation_threshold"),
        "standard": bool(loinc(form, origin)),
        "fixed_count": bool(origin and origin.defaults),
    }


@router.get("")
def catalog(db: Database):
    initial = originals(db)
    return [
        {
            **_meta(row),
            **_flags(row.payload, initial.get(row.code)),
            "code": row.code,
            "name": row.payload["name"],
            "scoring": row.payload["scoring"],
            "item_count": len(row.payload["items"]),
        }
        for row in current_editions(db)
    ]


def _history(db: Session, code: str):
    return db.scalars(
        select(InstrumentEdition).filter_by(code=code).order_by(InstrumentEdition.version.desc())
    ).all()


def _detail(rows, row):
    return {
        **_meta(row),
        **_flags(row.payload, rows[-1]),
        "history": [_meta(r) for r in rows],
        "payload": row.payload,
    }


@router.get("/{instrument_code}")
def detail(instrument_code: str, db: Database, version: int | None = None):
    if "\x00" in instrument_code:
        raise HTTPException(404, "Опросник не найден")
    rows = _history(db, instrument_code)
    row = next((r for r in rows if version is None or r.version == version), None)
    if not row:
        raise HTTPException(404, "Версия опросника не найдена")
    db.info["object_id"] = row.id
    return _detail(rows, row)


def _check(db: Session, form: Questionnaire):
    try:
        check_definition(form, db)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _plan(body: Draft, db: Session):
    rows = _history(db, body.payload.code)
    if (rows[0].version if rows else 0) != body.base_version:
        raise HTTPException(409, "Код уже занят или версия изменилась. Обновите список опросников.")
    _check(db, body.payload)
    payload = body.payload.model_dump()
    if rows and rows[0].payload == payload:
        raise HTTPException(422, "Опросник не изменился")
    flags = _flags(payload, rows[-1] if rows else None)
    plan = [str(db.info["account"].id), body.base_version, payload, flags]
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    return rows, payload, flags, digest


@router.post("/preview", dependencies=[Depends(_expert)])
def preview(body: Draft, db: Database):
    rows, payload, flags, digest = _plan(body, db)
    db.info["object_id"] = UUID(hex=digest[:32])
    return {
        "version": body.base_version + 1,
        "author": db.info["actor"],
        "created_at": None,
        "reason": body.reason,
        "payload": payload,
        "history": [_meta(r) for r in rows],
        **flags,
        "preview_token": digest,
    }


@router.post("/publish", dependencies=[Depends(_expert)])
def publish(body: Approval, db: Database):
    if not body.verified or not body.reason:
        raise HTTPException(422, "Подтвердите вычитку и укажите основание публикации")
    # Заголовки должны быть уникальны между всеми опросниками, включая одновременно создаваемые.
    db.execute(text("LOCK TABLE instrument_edition IN SHARE ROW EXCLUSIVE MODE"))
    rows, payload, _, digest = _plan(body, db)
    if body.preview_token != digest or not db.scalar(
        select(AuditEvent.id)
        .filter_by(
            actor=db.info["actor"],
            action="POST /api/instruments/preview",
            status=200,
            object_id=UUID(hex=digest[:32]),
        )
        .limit(1)
    ):
        raise HTTPException(409, "Сначала проверьте эту редакцию в предпросмотре")
    row = InstrumentEdition(
        code=body.payload.code,
        version=body.base_version + 1,
        author=db.info["actor"],
        reason=body.reason,
        payload=payload,
    )
    db.add(row)
    db.flush()
    db.info["object_id"] = row.id
    return _detail([row, *rows], row)


@router.get("/{instrument_code}/export")
def export_csv(instrument_code: str, db: Database, version: int | None = None):
    form = detail(instrument_code, db, version)["payload"]
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(HEADER)
    for i, (item, answer) in enumerate(zip_longest(form["items"], form["answers"]), 1):
        prefix = [form[k] for k in HEADER[:3]] if i == 1 else [""] * 3
        writer.writerow(
            [
                *prefix,
                i if item else "",
                item,
                answer and answer["label"],
                answer and answer["score"],
            ]
        )
    return Response(
        out.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{form["code"]}.csv"'},
    )


def _read_csv(data: bytes):
    rows = iter(read_rows(data.decode("utf-8-sig")))
    if next(rows, []) != HEADER:
        raise ValueError("Нужны заголовки " + ",".join(HEADER))
    items, answers = [], []
    meta = None
    for i, row in enumerate(rows, 1):
        if len(row) != len(HEADER) or i > 500:
            raise ValueError(f"Строка {i + 1}. Проверьте число колонок и лимит 500 строк")
        code, name, scoring, number, title, label, score = (cell.strip() for cell in row)
        if i == 1:
            meta = {"code": code, "name": name, "scoring": scoring or None}
        elif code or name or scoring:
            raise ValueError("Код, название и способ подсчёта указываются только в первой строке данных")
        if number or title:
            if not title or number != str(i) or len(items) != i - 1:
                raise ValueError(f"Строка {i + 1}. Проверьте текст и нумерацию пунктов с единицы")
            items.append(title)
        if label or score:
            if not label or len(answers) != i - 1 or (score and (not score.isdecimal() or len(score) > 4)):
                raise ValueError(f"Строка {i + 1}. Проверьте подпись ответа и целый балл")
            answers.append({"label": label, "score": int(score) if score else None})
        if not title and not label:
            raise ValueError(f"Строка {i + 1} пуста")
    if not meta:
        raise ValueError("В таблице нет пунктов")
    return Questionnaire(**meta, items=items, answers=answers)


@router.post("/import", dependencies=[Depends(_expert)])
def import_csv(file: UploadFile, db: Database) -> Questionnaire:
    data = file.file.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise HTTPException(413, "Размер CSV превышает 4 МБ")
    try:
        form = _read_csv(data)
    except (UnicodeError, ValidationError):
        raise HTTPException(
            422,
            "Проверьте кодировку UTF-8, код, название, способ подсчёта, пункты и ответы",
        ) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    _check(db, form)
    return form
