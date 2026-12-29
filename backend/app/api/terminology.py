"""Общий клинический словарь и проверка предложений экспертом."""

import re
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from ..auth.access import Database
from ..extraction.catalog import Term, catalog_terms, term_key
from ..extraction.measurements import normalized_unit
from ..extraction.term_text import term_name, valid_unit
from ..models import AuditEvent, TerminologyProposal

router = APIRouter(prefix="/api/terminology", tags=["Клинический словарь"])

_ICD = re.compile(r"[A-Z][0-9]{2}(?:\.[0-9]{1,2})?")
_ATC = re.compile(r"[A-Z][0-9]{2}[A-Z]{2}[0-9]{2}")
_LOINC = re.compile(r"([0-9]{4,5})-([0-9])")
_LOCAL = re.compile(r"local:[a-z][a-z0-9_-]{1,63}")
_ICD_TRANSLATION = str.maketrans("АВСЕКМНОРТХУФ", "ABCEKMHOPTXYF")


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_type: Literal["diagnosis", "symptom", "event", "medication", "measurement"]
    label: str = Field(min_length=1, max_length=120)
    code: str | None = Field(default=None, max_length=128)
    unit: str | None = Field(default=None, max_length=32)
    alias: str | None = Field(default=None, max_length=120)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "rejected", "revoked"]
    code: str | None = Field(default=None, max_length=128)


def _code(fact_type: str, value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    value = value.strip()
    if fact_type == "diagnosis":
        canonical = value.upper().translate(_ICD_TRANSLATION)
        if _ICD.fullmatch(canonical):
            return canonical
        raise HTTPException(422, "Укажите код МКБ-10 в формате F41.1")
    canonical = value.lower()
    if _LOCAL.fullmatch(canonical) and len(re.findall(r"\d", canonical)) <= 4:
        return canonical
    if fact_type == "medication" and _ATC.fullmatch(value.upper()):
        return value.upper()
    if fact_type == "measurement" and (match := _LOINC.fullmatch(value)):
        digits = [int(char) * (2 if index % 2 == 0 else 1) for index, char in enumerate(reversed(match[1]))]
        if (sum(digit // 10 + digit % 10 for digit in digits) + int(match[2])) % 10 == 0:
            return value
    raise HTTPException(422, "Укажите корректный код для этого типа или оставьте поле пустым")


def _unit(fact_type: str, value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    if fact_type != "measurement" or not valid_unit(value):
        raise HTTPException(422, "Укажите допустимую единицу измерения, например мг/л или %")
    return re.sub(r"\s*/\s*", "/", " ".join(value.split()))


def _rows(db: Database, write: bool = False) -> list[TerminologyProposal]:
    if write:
        # Проверки конфликтов и решение выполняются над одним состоянием словаря.
        db.execute(text("LOCK TABLE terminology_proposal IN SHARE ROW EXCLUSIVE MODE"))
    return list(
        db.scalars(
            select(TerminologyProposal).order_by(
                TerminologyProposal.created_at.desc(), TerminologyProposal.id
            )
        )
    )


def _view(entry: TerminologyProposal) -> dict:
    return {
        "id": entry.id,
        "fact_type": entry.fact_type,
        "label": entry.label,
        "code": entry.code,
        "unit": entry.unit,
        "alias": entry.alias,
        "status": entry.status,
        "created_by": entry.created_by,
        "reviewed_by": entry.reviewed_by,
        "created_at": entry.created_at,
        "reviewed_at": entry.reviewed_at,
    }


def _alias_target(
    body: Proposal, label: str, rows: list[TerminologyProposal], catalog: list[Term]
) -> tuple[Term, uuid.UUID | None]:
    key = body.fact_type, term_key(body.code or ""), term_key(label)
    target = next(
        (
            term
            for term in catalog
            if (term.fact_type, term_key(term.code or ""), term_key(term.label)) == key
        ),
        None,
    )
    if target is None:
        raise HTTPException(409, "Выберите действующий термин с указанным названием и кодом")
    if body.unit and normalized_unit(body.unit) != normalized_unit(target.unit or ""):
        raise HTTPException(422, "Единица синонима должна совпадать с единицей действующего термина")
    target_entry = next(
        (
            row
            for row in rows
            if row.status == "approved"
            and row.alias is None
            and (row.fact_type, row.code, row.label) == (target.fact_type, target.code, target.label)
        ),
        None,
    )
    return target, target_entry.id if target_entry else None


def _available(entry: TerminologyProposal, rows: list[TerminologyProposal], catalog: list[Term]) -> None:
    phrase = term_key(entry.alias or entry.label)
    if any(
        term_key(term.label) == phrase
        or term.pattern.fullmatch(phrase)
        or (term.fact_type != entry.fact_type and term.pattern.search(phrase))
        or (
            entry.alias is None
            and entry.code
            and term.fact_type == entry.fact_type
            and term.code == entry.code
        )
        for term in catalog
    ):
        raise HTTPException(409, "Название, синоним или код уже есть в словаре")
    for row in rows:
        if row.id == entry.id:
            continue
        if row.status == "pending" and (
            term_key(row.alias or row.label) == phrase
            or (
                row.alias is None
                and entry.alias is None
                and entry.code
                and row.fact_type == entry.fact_type
                and row.code == entry.code
            )
        ):
            raise HTTPException(409, "Такое предложение уже ожидает решения эксперта")
        if (
            row.status == "revoked"
            and row.alias is None
            and entry.alias is None
            and row.fact_type == entry.fact_type
        ):
            same_label = term_key(row.label) == phrase
            same_code = row.code == entry.code
            if entry.code and (same_label != same_code or (same_code and row.unit != entry.unit)):
                raise HTTPException(409, "Код и исходные атрибуты отозванного термина связаны с историей")


def _record_decision(db: Database, entry: TerminologyProposal, status: str, now: datetime) -> None:
    entry.status = status
    entry.reviewed_by = db.info["actor"]
    entry.reviewed_at = now
    db.add(
        AuditEvent(actor=entry.reviewed_by, object_id=entry.id, action=f"terminology.{status}", status=200)
    )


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
    _available(entry, rows, catalog)
    db.add(entry)
    db.flush()
    db.info["object_id"] = entry.id
    return _view(entry)


@router.post("/{entry_id}/decision")
def decide(entry_id: uuid.UUID, body: Decision, db: Database) -> dict:
    if db.info["account"].role != "expert":
        raise HTTPException(403, "Решение по словарю доступно только психиатру-эксперту")
    db.info["object_id"] = entry_id
    rows = _rows(db, write=True)
    entry = next((row for row in rows if row.id == entry_id), None)
    if entry is None:
        raise HTTPException(404, "Предложение не найдено")
    required = "approved" if body.status == "revoked" else "pending"
    if entry.status != required:
        raise HTTPException(409, "Статус уже изменился. Обновите словарь.")
    if body.code is not None and (
        body.status != "approved" or entry.alias is not None or entry.fact_type != "diagnosis"
    ):
        raise HTTPException(422, "Код указывается только при одобрении нового диагноза")
    if body.status == "approved":
        catalog = catalog_terms(rows)
        if entry.alias is not None:
            target, target_id = _alias_target(
                Proposal(fact_type=entry.fact_type, label=entry.label, code=entry.code),
                entry.label,
                rows,
                catalog,
            )
            if target_id != entry.target_id or target.unit != entry.unit:
                raise HTTPException(409, "Исходный термин изменился. Предложите синоним заново.")
        elif entry.fact_type == "diagnosis":
            entry.code = _code(entry.fact_type, body.code)
            if not entry.code:
                raise HTTPException(422, "Эксперт должен указать код МКБ-10 для нового диагноза")
        elif entry.code is None:
            stable_id = uuid.uuid5(
                uuid.NAMESPACE_URL, f"clinical-system/{entry.fact_type}/{term_key(entry.label)}"
            )
            entry.code = f"local:{stable_id.hex}"
        _available(entry, rows, catalog)
    now = datetime.now(UTC)
    _record_decision(db, entry, body.status, now)
    if body.status == "revoked" and entry.alias is None:
        for row in rows:
            if row.target_id == entry.id and row.status == "approved":
                _record_decision(db, row, "revoked", now)
    db.flush()
    return _view(entry)
