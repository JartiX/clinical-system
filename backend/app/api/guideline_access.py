"""Проверки роли, принадлежности, блокировки и версии для операций с КР."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import undefer

from ..auth.access import Database
from ..hypotheses.checks import outdated
from ..models import GuidelineCheck, GuidelineDraft, GuidelineEdition


def _expert(db):
    if db.info["account"].role != "expert":
        raise HTTPException(403, "Обновление доступно только психиатру-эксперту")


def _edition(db: Database, edition_id: str) -> GuidelineEdition:
    if "\x00" in edition_id or len(edition_id) > 32:
        raise HTTPException(422, "Проверьте код редакции.")
    item = db.get(GuidelineEdition, edition_id)
    if not item:
        raise HTTPException(404, "Редакция не найдена.")
    return item


def _draft(db: Database, draft_id: UUID, version: int | None = None, *, payload=True) -> GuidelineDraft:
    query = select(GuidelineDraft).where(
        GuidelineDraft.id == draft_id, GuidelineDraft.owner_id == db.info["account"].id
    )
    if payload:
        query = query.options(undefer(GuidelineDraft.payload))
    if version is not None:
        # После ожидания блокировки нужна свежая версия, даже если сверка уже читала черновик.
        query = query.with_for_update().execution_options(populate_existing=True)
    row = db.scalar(query)
    if not row:
        raise HTTPException(404, "Черновик недоступен. Проверьте раздел «Мои черновики».")
    if version is not None and row.version != version:
        raise HTTPException(
            409, "Черновик изменился в другой вкладке. Скачайте свои правки и откройте его заново."
        )
    db.info["object_id"] = row.id
    return row


def _lock_check_links(db):
    # Начало сверки и удаление черновика должны видеть одну и ту же привязку.
    # Блокировка таблицы сверок мешала фиксации результата уже взятой страницы.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('guideline_check_links'))"))


def _check(db, key, *, write=False):
    _expert(db)
    if write:
        db.execute(text("LOCK TABLE guideline_edition IN SHARE MODE"))
    check = db.get(GuidelineCheck, key, with_for_update=write)
    if not check or (
        not check.edition_id and not check.published_id and check.owner_id != db.info["account_id"]
    ):
        raise HTTPException(404, "Сверка недоступна.")
    db.info["object_id"] = check.id
    if write and (check.published_id or check.owner_id != db.info["account_id"]):
        raise HTTPException(409, "Сверка закрыта или принадлежит другому эксперту.")
    if write and outdated(db, check):
        raise HTTPException(409, "Редакция больше не действует. Откройте актуальную публикацию.")
    return check
