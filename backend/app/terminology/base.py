"""Версии названий исходных понятий и проверка связанных синонимов."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

from ..auth.access import Database
from ..extraction.catalog import Term, base_edits, base_terms, catalog_terms, term_key
from ..extraction.term_text import term_name
from ..models import TerminologyBaseEdit, TerminologyProposal
from .exchange import digest
from .service import (
    Availability,
    _rows,
    expert,
    load_versions,
    phrase_parts,
    record_version,
)


class BaseChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    label: str | None = Field(default=None, min_length=1, max_length=120)
    restore_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def check_choice(self):
        if (self.label is None) == (self.restore_version is None):
            raise ValueError("Укажите новое название или выберите версию для восстановления.")
        return self


class BaseEdit(BaseChange):
    token: str = Field(pattern=r"^[a-f0-9]{64}$")
    verified: StrictBool

    @field_validator("verified")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Подтвердите проверку формулировки.")
        return value

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]

    @field_validator("reason")
    @classmethod
    def check_reason(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Уберите управляющие символы из причины.")
        return value


def _base(base_id: uuid.UUID) -> Term:
    term = next((term for term in base_terms() if term.base_id == base_id), None)
    if term is None:
        raise HTTPException(404, "Исходное понятие не найдено.")
    return term


def _version(term: Term, edit: TerminologyBaseEdit | None) -> dict:
    return {
        "base_id": term.base_id,
        "original_label": term.label,
        "fact_type": term.fact_type,
        "code": term.code,
        "unit": term.unit,
        "calculation": term.calculation,
        "label": edit.label if edit else term.label,
        "version": edit.version if edit else 1,
        "updated_at": edit.updated_at if edit else None,
        "updated_by": edit.updated_by if edit else None,
        "reason": edit.reason if edit else None,
    }


def history(db: Database, base_id: uuid.UUID) -> list[dict]:
    term = _base(base_id)
    db.info["object_id"] = base_id
    edit = db.get(TerminologyBaseEdit, base_id)
    return [_version(term, edit), *reversed(edit.versions if edit else ())]


def _change(db: Database, base_id: uuid.UUID, body: BaseChange, *, write: bool = False):
    expert(db)
    term = _base(base_id)
    db.info["object_id"] = base_id
    rows = _rows(db, write=write)
    edits = base_edits(db)
    edit = next((entry for entry in edits if entry.id == base_id), None)
    current = _version(term, edit)
    if body.version != current["version"]:
        raise HTTPException(409, "Понятие изменилось. Обновите словарь и проверьте название заново.")
    label = body.label
    if body.restore_version is not None:
        past = next(
            (
                version
                for version in (edit.versions if edit else ())
                if version["version"] == body.restore_version
            ),
            None,
        )
        if past is None:
            raise HTTPException(409, "Выберите предыдущую версию этого понятия.")
        label = past["label"]
    try:
        label = term_name(label)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if label == current["label"]:
        raise HTTPException(422, "Новое название совпадает с действующим.")
    linked = [
        row
        for row in rows
        if row.alias
        and row.target_id is None
        and (row.fact_type, row.code) == (term.fact_type, term.code)
        and row.status in {"pending", "approved"}
    ]
    name = term_key(label)
    if any(term_key(row.alias) == name for row in linked):
        raise HTTPException(409, "Название уже занято синонимом этого понятия.")
    catalog = catalog_terms(rows, edits)
    # Исходное название было зарезервировано и сохраняет предусмотренные поставкой пересечения.
    if name not in {term_key(term.label), term_key(current["label"])}:
        others = [item for item in catalog if item.base_id != base_id]
        candidate = TerminologyProposal(fact_type=term.fact_type, code=term.code, unit=term.unit, label=label)
        Availability(rows, others).check(candidate)
        name_parts = set(phrase_parts(name))
        for row in rows:
            if row.status == "pending" and row.fact_type != term.fact_type:
                pending = term_key(row.alias or row.label)
                if pending in name_parts or any(part == name for part in phrase_parts(pending)):
                    raise HTTPException(
                        409,
                        "Название перекрывает предложение, ожидающее решения эксперта.",
                    )
    proposed = {
        **current,
        "label": label,
        "version": body.version + 1,
        "updated_at": None,
        "updated_by": db.info["actor"],
        "reason": None,
    }
    token = digest(
        [
            db.info["account"].id,
            current,
            proposed,
            body.restore_version,
            [(row.id, row.version) for row in rows],
            [(item.base_id, item.label, item.version, item.pattern.pattern) for item in catalog],
        ]
    )
    return (
        term,
        edit,
        rows,
        linked,
        {
            "token": token,
            "current": current,
            "proposed": proposed,
            "pending_aliases": sum(row.status == "pending" for row in linked),
            "approved_aliases": sum(row.status == "approved" for row in linked),
        },
    )


def preview(db: Database, base_id: uuid.UUID, body: BaseChange) -> dict:
    return _change(db, base_id, body)[-1]


def apply(db: Database, base_id: uuid.UUID, body: BaseEdit) -> dict:
    from ..terminology_snapshots import save_snapshot

    term, edit, rows, linked, plan = _change(db, base_id, body, write=True)
    if body.token != plan["token"]:
        raise HTTPException(409, "Словарь или название изменились. Проверьте правку заново.")
    save_snapshot(db, rows, "baseline", None)
    if edit is None:
        edit = TerminologyBaseEdit(id=base_id, versions=[])
        db.add(edit)
    now = datetime.now(UTC)
    edit.versions = [*edit.versions, jsonable_encoder(plan["current"])]
    edit.label = plan["proposed"]["label"]
    edit.version = plan["proposed"]["version"]
    edit.updated_by = db.info["actor"]
    edit.updated_at = now
    edit.reason = body.reason
    load_versions(db, linked)
    for row in linked:
        record_version(db, row, now)
        row.label = edit.label
    db.flush()
    save_snapshot(db, rows, "base_edit", base_id)
    return _version(term, edit)
