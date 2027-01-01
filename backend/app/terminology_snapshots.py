"""Версионные CSV словаря, создаваемые в транзакции с публикацией."""

import csv
import hashlib
import io
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from .extraction.catalog import base_edits, catalog_terms
from .models import TerminologyProposal, TerminologySnapshot
from .terminology.exchange import export_csv


def latest_snapshot(db: Session) -> TerminologySnapshot | None:
    return db.scalar(select(TerminologySnapshot).order_by(TerminologySnapshot.number.desc()).limit(1))


def save_snapshot(
    db: Session, rows: list[TerminologyProposal], action: str, object_id: UUID | None
) -> TerminologySnapshot:
    """Вызывать под общей блокировкой записи словаря. Одинаковые соседние версии не нужны."""
    catalog = catalog_terms(rows, base_edits(db))
    content = export_csv(catalog)
    checksum = hashlib.sha256(content).hexdigest()
    last = latest_snapshot(db)
    if last and last.checksum == checksum:
        return last
    snapshot = TerminologySnapshot(
        actor=None if action == "baseline" else db.info.get("actor"),
        action=action,
        object_id=object_id,
        terms=len(catalog),
        aliases=sum(len(t.aliases) for t in catalog),
        checksum=checksum,
        content=content,
    )
    db.add(snapshot)
    db.flush()
    return snapshot


def split_rows(raw: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=";"))


def compare_snapshots(previous: bytes, current: bytes) -> list[dict]:
    """Идентичность понятия определяется кодом и типом. Синонимы сравниваем по формулировке."""

    def index(raw):
        return {(r["fact_type"], r["code"], r["alias"]): r for r in split_rows(raw)}

    old, new = index(previous), index(current)
    result = []
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        if key[2] and before and after and before["unit"] == after["unit"]:
            # При переименовании названия все синонимы привязаны к этому же коду.
            continue
        result.append({"before": before, "after": after})
    return result
