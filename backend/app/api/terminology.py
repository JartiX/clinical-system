"""Общий клинический словарь и проверка предложений экспертом."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..auth.access import Database
from ..extraction.catalog import catalog_terms, term_key
from ..extraction.term_text import term_name
from ..models import TerminologyProposal
from ..terminology.service import (
    Availability,
    Decision,
    Proposal,
    _alias_target,
    _code,
    _rows,
    _unit,
    _view,
    change_status,
    check_version,
    expert,
    find_entry,
    load_versions,
    moderate,
    record_version,
)

router = APIRouter(prefix="/api/terminology", tags=["Клинический словарь"])


@router.get("")
def terminology(db: Database) -> dict:
    rows = _rows(db)
    return {
        "terms": [
            {
                "fact_type": term.fact_type,
                "code": term.code,
                "label": term.label,
                "unit": term.unit,
                "aliases": term.aliases,
                "extension": term.extension,
            }
            for term in catalog_terms(rows)
        ],
        "proposals": [_view(row) for row in rows],
    }


@router.post("", status_code=201)
def propose(body: Proposal, db: Database) -> dict:
    try:
        label = term_name(body.label)
        alias = term_name(body.alias) if body.alias is not None else None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    rows = _rows(db, write=True)
    catalog = catalog_terms(rows)
    entry = TerminologyProposal(
        fact_type=body.fact_type, label=label, alias=alias, created_by=db.info["actor"]
    )
    if alias is None:
        entry.code = _code(body.fact_type, body.code)
        entry.unit = _unit(body.fact_type, body.unit)
    else:
        target, entry.target_id = _alias_target(body, label, rows, catalog)
        entry.label, entry.code, entry.unit = target.label, target.code, target.unit
    Availability(rows, catalog).check(entry)
    db.add(entry)
    db.flush()
    db.info["object_id"] = entry.id
    return _view(entry)


@router.post("/{entry_id}/decision")
def decide(entry_id: uuid.UUID, body: Decision, db: Database) -> dict:
    expert(db)
    db.info["object_id"] = entry_id
    rows = _rows(db, write=True)
    entry = find_entry(rows, entry_id)
    if entry.import_id and body.status != "revoked":
        raise HTTPException(409, "Проверьте строку в истории импорта")
    if body.status == "revoked":
        if entry.status != "approved" or body.code is not None:
            raise HTTPException(409, "Нельзя отозвать эту запись. Обновите словарь.")
        if body.version is not None or entry.version > 2:
            check_version(entry, body.version)
        now = datetime.now(UTC)
        linked = [r for r in rows if r.target_id == entry.id and r.status in {"pending", "approved"}]
        if any(
            r.target_id == entry.id and r.import_id != entry.import_id and r.status in {"pending", "approved"}
            for r in rows
        ):
            raise HTTPException(409, "Сначала отклоните или отзовите синонимы из других источников.")
        load_versions(db, [entry, *linked])
        for row in [entry, *linked]:
            change_status(db, row, "revoked" if row.status == "approved" else "rejected", now)
    else:
        check_version(entry, body.version)
        codes = {entry.id: body.code} if body.code is not None else {}
        moderate(db, rows, [entry], body.status, codes)
    db.flush()
    return _view(entry)


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    label: str = Field(min_length=1, max_length=120)
    code: str | None = Field(default=None, max_length=128)
    unit: str | None = Field(default=None, max_length=32)


@router.get("/{entry_id}/versions")
def versions(entry_id: uuid.UUID, db: Database):
    db.info["object_id"] = entry_id
    entry = db.get(TerminologyProposal, entry_id)
    if not entry:
        raise HTTPException(404, "Запись не найдена")
    return [_view(entry), *reversed(entry.versions)]


@router.post("/{entry_id}/edit")
def edit(entry_id: uuid.UUID, body: Edit, db: Database):
    rows = _rows(db, write=True)
    entry = find_entry(rows, entry_id)
    db.info["object_id"] = entry_id
    if entry.status not in {"pending", "approved"}:
        raise HTTPException(409, "Архивная запись доступна только для просмотра.")
    if (
        entry.status == "approved"
        or entry.created_by != db.info["actor"]
        or (entry.edited_by and entry.edited_by != entry.created_by)
    ):
        expert(db)
    check_version(entry, body.version)
    try:
        phrase = term_name(body.label)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if entry.alias or entry.status == "approved":
        if body.code is not None or body.unit is not None:
            raise HTTPException(422, "Код и единица закреплены за понятием.")
        code, unit = entry.code, entry.unit
    else:
        code = (
            _code(entry.fact_type, body.code)
            if "code" in body.model_fields_set and body.code != entry.code
            else entry.code
        )
        unit = _unit(entry.fact_type, body.unit) if "unit" in body.model_fields_set else entry.unit
    if (phrase, code, unit) == (entry.alias or entry.label, entry.code, entry.unit):
        raise HTTPException(422, "Измените хотя бы одно поле.")
    now = datetime.now(UTC)
    linked_rows = [r for r in rows if r.target_id == entry_id and r.status in {"pending", "approved"}]
    load_versions(db, [entry, *linked_rows])
    record_version(db, entry, now)
    entry.edited_by = db.info["actor"]
    if entry.alias:
        entry.alias = phrase
    else:
        entry.label, entry.code, entry.unit = phrase, code, unit
    # При переименовании сверяемся с остальными понятиями, включая их синонимы.
    others = [r for r in rows if r.id != entry_id]
    Availability(others, catalog_terms(others)).check(entry)
    if not entry.alias:
        for linked in linked_rows:
            if term_key(linked.alias) == term_key(phrase):
                raise HTTPException(409, "Название уже занято синонимом этого понятия.")
            record_version(db, linked, now)
            linked.label, linked.code, linked.unit = phrase, code, unit
    db.flush()
    return _view(entry)
