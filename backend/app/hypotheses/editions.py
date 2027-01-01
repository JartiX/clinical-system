"""Чтение неизменяемых редакций и сверка состояния публикации."""

from collections.abc import Iterable
from hashlib import sha256
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import GuidelineEdition, GuidelinePublication
from .guideline_schema import Guideline, Item
from .import_guidelines import initial_titles


def display_items(edition: GuidelineEdition) -> Iterable[dict]:
    # Совместимость с экземплярами, обновлёнными без отдельной команды load-content.
    titles = edition.display_titles
    if titles is None:
        titles = initial_titles(edition)
    for item in edition.items:
        title = titles.get(item.get("item_id", item["id"]))
        if title:
            yield {**item, "source_section": item["section"], "section": title}
        else:
            yield item


def document(edition: GuidelineEdition, *, raw: bool = False) -> Guideline:
    """Собрать переносимый документ без полей выдачи, сохранив номера и порядок пунктов."""
    first = edition.items[0]
    items = edition.items if raw else display_items(edition)
    return Guideline(
        id=edition.guideline_id,
        title=first["title"],
        version=first["version"],
        pages=first["pages"],
        source_file=first["source_file"],
        items=[
            Item(
                id=item["item_id"],
                **{key: item[key] for key in Item.model_fields if key != "id" and key in item},
            )
            for item in items
        ],
    )


def revision(code: str, edition_id: str | None, publication_id: UUID | None) -> str:
    """Отличать публикацию A → B → A от исходной A, даже когда тексты совпали."""
    return sha256(f"{code}/{edition_id}/{publication_id}".encode()).hexdigest()


def basis(db: Session, code: str) -> dict:
    row = db.execute(
        select(GuidelineEdition.id, GuidelinePublication.id)
        .outerjoin(GuidelinePublication, GuidelinePublication.edition_id == GuidelineEdition.id)
        .where(GuidelineEdition.guideline_id == code, GuidelineEdition.is_current)
        .order_by(GuidelinePublication.number.desc())
        .limit(1)
    ).first()
    previous, publication_id = row or (None, None)
    return {"previous": previous, "revision": revision(code, previous, publication_id)}


def history(db: Session, code: str) -> dict:
    rows = db.execute(
        select(
            GuidelineEdition.id,
            GuidelineEdition.is_current,
            GuidelineEdition.items[0]["version"].astext,
            GuidelineEdition.items[0]["title"].astext,
            GuidelineEdition.items[0]["source_file"].astext,
            func.jsonb_array_length(GuidelineEdition.items),
            GuidelinePublication,
        )
        .outerjoin(GuidelinePublication, GuidelinePublication.edition_id == GuidelineEdition.id)
        .where(GuidelineEdition.guideline_id == code)
        .order_by(GuidelinePublication.number.desc().nulls_last(), GuidelineEdition.id)
    )
    publications = []
    previous = current_publication = None
    for edition_id, current, version, title, source_file, count, event in rows:
        active = current and previous is None
        if active:
            previous = edition_id
            current_publication = event.id if event else None
        publications.append(
            {
                "id": event.id if event else edition_id,
                "edition_id": edition_id,
                "version": version,
                "title": title,
                "source_file": source_file,
                "count": count,
                "is_current": active,
                "kind": event.kind if event else "initial",
                "author": event.author if event else None,
                "reason": event.reason if event else None,
                "created_at": event.created_at if event else None,
            }
        )
    return {
        "previous": previous,
        "revision": revision(code, previous, current_publication),
        "publications": publications,
    }
