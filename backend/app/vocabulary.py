"""Начальные справочники и версии подписей для администрирования."""

from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .content import Content
from .models import VocabularyEntry

EDITABLE_KINDS = ("document_type", "specialty")


def lock_vocabulary(session: Session) -> None:
    # Общая блокировка загрузчика и редактора защищает и ещё не созданные коды.
    session.execute(text("LOCK TABLE vocabulary IN SHARE ROW EXCLUSIVE MODE"))


def snapshot(entry: VocabularyEntry) -> dict:
    meta = entry.attributes.get("editor", {})
    return {
        "label": entry.label, "description": entry.description,
        "version": meta.get("version", 1), "actor": meta.get("actor"), "at": meta.get("at"),
    }


def revise(entry: VocabularyEntry, label: str, description: str | None, actor: str | None) -> None:
    """Запоминаем предыдущую подпись, включая исходную из поставки."""
    meta = entry.attributes.get("editor", {})
    previous = [snapshot(entry)] if entry.id is not None else []
    entry.attributes = {
        **entry.attributes,
        "editor": {
            "actor": actor, "at": datetime.now(UTC).isoformat(),
            "version": meta.get("version", 1) + 1 if previous else 1,
            "history": [*meta.get("history", []), *previous],
        },
    }
    entry.label, entry.description = label, description


def sync_vocabulary(session: Session, content: Content) -> dict:
    """Добавляет новые строки и обновляет подписи. Строки не удаляются: на них могут ссылаться данные."""
    lock_vocabulary(session)
    entries = session.scalars(select(VocabularyEntry).execution_options(populate_existing=True))
    existing = {(v.kind, v.code): v for v in entries}
    added = updated = 0
    for row in content.vocabulary:
        entry = existing.get((row.kind, row.code))
        if entry is None:
            session.add(
                VocabularyEntry(kind=row.kind, code=row.code, label=row.label, description=row.description)
            )
            added += 1
        elif entry.label != row.label or entry.description != row.description:
            if row.kind in EDITABLE_KINDS:
                if entry.attributes.get("editor", {}).get("actor") is not None:
                    continue
                revise(entry, row.label, row.description, None)
            else:
                entry.label, entry.description = row.label, row.description
            updated += 1
    session.flush()
    supplied = {(r.kind, r.code) for r in content.vocabulary}
    stale = sorted(f"{k}/{c}" for k, c in existing.keys() - supplied)
    return {"added": added, "updated": updated, "not_in_csv": stale}
