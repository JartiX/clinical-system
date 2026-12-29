"""Чтение публикаций словаря и сравнение содержимого по кодам."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import undefer

from ..auth.access import Database
from ..models import TerminologySnapshot
from ..terminology_snapshots import compare_snapshots

router = APIRouter(tags=["История словаря"])
BASE = "/api/terminology/snapshots"
ADMIN = "/api/admin/terminology/snapshots"
Number = Annotated[int, Path(ge=1, le=2147483647)]


def _snapshot(db: Database, number: int):
    result = db.get(TerminologySnapshot, number, options=[undefer(TerminologySnapshot.content)])
    if not result:
        raise HTTPException(404, "Версия словаря не найдена.")
    db.info["object_id"] = result.object_id
    return result


@router.get(BASE)
@router.get(ADMIN)
def snapshots(db: Database):
    return list(
        db.execute(
            select(
                TerminologySnapshot.number,
                TerminologySnapshot.created_at,
                TerminologySnapshot.actor,
                TerminologySnapshot.action,
                TerminologySnapshot.object_id,
                TerminologySnapshot.terms,
                TerminologySnapshot.aliases,
                TerminologySnapshot.checksum,
            ).order_by(TerminologySnapshot.number.desc())
        ).mappings()
    )


@router.get(BASE + "/{number}/export.csv")
@router.get(ADMIN + "/{number}/export.csv")
def export_snapshot(db: Database, number: Number):
    item = _snapshot(db, number)
    return Response(
        item.content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="terminology-v{number}.csv"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(BASE + "/{number}/compare")
@router.get(ADMIN + "/{number}/compare")
def compare(db: Database, number: Number, previous: Annotated[int, Query(ge=1, le=2147483647)]):
    if previous >= number:
        raise HTTPException(422, "Выберите более раннюю версию для сравнения.")
    old = _snapshot(db, previous)
    new = _snapshot(db, number)
    return compare_snapshots(old.content, new.content)
