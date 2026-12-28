"""Эксперт проверяет полный текст перед сменой действующей редакции."""

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError
from sqlalchemy import select, text

from ..auth.access import Database
from ..hypotheses.import_guidelines import MAX_BYTES, Guideline, install, parse_document
from ..models import GuidelineEdition

router = APIRouter(prefix="/api/guidelines", tags=["Клинические рекомендации"])


def _expert(db):
    if db.info["account"].role != "expert":
        raise HTTPException(403, "Обновление доступно только психиатру-эксперту")


def _current(db, code: str):
    return db.scalar(
        select(GuidelineEdition.id).where(GuidelineEdition.guideline_id == code, GuidelineEdition.is_current)
    )


@router.post("/preview")
def preview(
    db: Database,
    file: Annotated[UploadFile, File()],
    guideline_code: Annotated[str, Form()] = "",
    title: Annotated[str, Form()] = "",
    version: Annotated[str, Form()] = "",
):
    _expert(db)
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(422, "Файл больше 16 МиБ")
    name = file.filename or ""
    try:
        if name.lower().endswith(".pdf"):
            from ..hypotheses.pdf import parse_pdf

            parsed = parse_pdf(data, guideline_code.strip(), title.strip(), version.strip())
            doc = parse_document(Guideline.model_validate(parsed).model_dump_json().encode(), "source.json")
        elif name.lower().endswith(".json"):
            doc = parse_document(data, name)
        else:
            raise ValueError("Выберите отдельный JSON или PDF клинической рекомендации")
    except ValidationError as exc:
        raise HTTPException(422, "Проверьте код, название и редакцию документа") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"document": doc, "previous": _current(db, doc.id)}


class Import(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: str | None
    document: Guideline
    verified: StrictBool


@router.post("/import")
def publish(body: Import, db: Database):
    _expert(db)
    if body.verified is not True:
        raise HTTPException(422, "Сначала сверьте пункты с исходным документом")
    try:
        doc = parse_document(body.document.model_dump_json().encode(), "source.json")
        db.execute(text("LOCK TABLE guideline_edition IN SHARE ROW EXCLUSIVE MODE"))
        if _current(db, doc.id) != body.previous:
            raise HTTPException(409, "Редакция уже изменилась. Откройте файл заново и проверьте его.")
        count = install(db, [doc])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"count": count, "changed": body.previous != _current(db, doc.id)}
