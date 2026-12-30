"""Предпросмотр, запись и модерация партий клинического словаря."""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..auth.access import Database
from ..extraction.catalog import base_edits, catalog_terms
from ..models import TerminologyImport, TerminologyProposal
from ..terminology.exchange import (
    LIMIT,
    MAX_ROWS,
    Planner,
    digest,
    export_csv,
    export_parts,
    parse,
)
from ..terminology.service import (
    _rows,
    _view,
    change_status,
    expert,
    load_versions,
    moderate,
    publish_own,
)

router = APIRouter(tags=["Обмен клиническим словарём"])
BASE = "/api/terminology"
IMPORTS = BASE + "/imports"


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class Selection(Revision):
    status: Literal["approved", "rejected"]
    ids: list[UUID] = Field(min_length=1, max_length=MAX_ROWS)
    codes: dict[UUID, str] = Field(default_factory=dict, max_length=MAX_ROWS)


def _download(content, name):
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.csv"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(BASE + "/template.csv")
def template():
    return _download(export_csv(), "terminology-template")


@router.get("/api/admin/terminology/export.csv")
@router.get(BASE + "/export.csv")
def export(db: Database):
    return _download(export_csv(catalog_terms(_rows(db), base_edits(db))), "terminology")


@router.get("/api/admin/terminology/export.zip")
@router.get(BASE + "/export.zip")
def parts(db: Database):
    return Response(
        export_parts(catalog_terms(_rows(db), base_edits(db))),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="terminology.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/admin/terminology")
def summary(db: Database):
    rows = _rows(db)
    catalog = catalog_terms(rows, base_edits(db))
    return {
        "terms": len(catalog),
        "aliases": sum(len(t.aliases) for t in catalog),
        "pending": sum(r.status == "pending" for r in rows),
        "imports": db.query(TerminologyImport).count(),
    }


def _revision(batch, entries):
    return digest([batch.id, batch.rolled_back_at, sorted((str(e.id), e.version) for e in entries)])


def _summary(batch, entries):
    counts = Counter(e.status for e in entries)
    return {
        "id": batch.id,
        "created_at": batch.created_at,
        "created_by": batch.created_by,
        "rolled_back_at": batch.rolled_back_at,
        "rolled_back_by": batch.rolled_back_by,
        "counts": {
            **{k: counts[k] for k in ("pending", "approved", "rejected", "revoked")},
            "duplicate": len(batch.duplicates),
            "excluded": len(batch.excluded),
        },
        "total": len(entries) + len(batch.duplicates) + len(batch.excluded),
        "revision": _revision(batch, entries),
    }


def _dependencies(batch, entries, rows):
    concepts = {e.id for e in entries if not e.alias and e.status in {"pending", "approved"}}
    return [
        r
        for r in rows
        if r.import_id != batch.id and r.target_id in concepts and r.status in {"pending", "approved"}
    ]


def _detail(batch, entries, rows):
    related = _dependencies(batch, entries, rows)
    return {
        **_summary(batch, entries),
        "rows": [_view(e) for e in sorted(entries, key=lambda r: r.line)],
        "duplicates": batch.duplicates,
        "excluded": batch.excluded,
        "blockers": len(related),
        "dependencies": [{"alias": e.alias, "label": e.label, "status": e.status} for e in related],
    }


def _load(db, batch_id, revision=None):
    rows = _rows(db, write=revision is not None)
    batch = db.get(TerminologyImport, batch_id)
    if not batch:
        raise HTTPException(404, "Партия не найдена")
    db.info["object_id"] = batch.id
    entries = [r for r in rows if r.import_id == batch.id]
    if revision and (batch.rolled_back_at or _revision(batch, entries) != revision):
        raise HTTPException(409, "Состав партии изменился. Обновите список и проверьте его заново.")
    return batch, entries, rows


def _plan(db, file, edits, token=None, *, publish=False):
    parsed, fingerprint = parse(file.file.read(LIMIT + 1), edits)
    rows = _rows(db, write=token is not None)
    # Повтор после обрыва ответа возвращает прежнюю партию независимо от дальнейших решений.
    receipt_parts = [token, fingerprint, db.info["account"].id]
    if publish:
        receipt_parts.append("publish")
    receipt = digest(receipt_parts)
    if token is not None:
        prior = db.scalar(select(TerminologyImport).where(TerminologyImport.token == receipt))
        if prior:
            db.info["object_id"] = prior.id
            return _summary(prior, [r for r in rows if r.import_id == prior.id])
    planner = Planner(rows, base_edits(db))
    planner.prepare(parsed)
    preview = [line.view() for line in parsed]
    expected = digest(
        [
            db.info["account"].id,
            fingerprint,
            preview,
            [(str(r.id), r.version) for r in rows],
            [(t.fact_type, t.code, t.label, t.unit, t.pattern.pattern, t.version) for t in planner.catalog],
        ]
    )
    if token is None:
        return {"token": expected, "rows": preview}
    if token != expected:
        raise HTTPException(409, "Файл, правки или словарь изменились. Проверьте строки заново.")
    if any(line.status in {"conflict", "invalid"} for line in parsed):
        raise HTTPException(422, "Сначала исправьте или исключите все ошибочные и конфликтующие строки.")
    entries = [line.entry for line in parsed if line.entry is not None]
    if not entries:
        raise HTTPException(422, "В файле нет новых предложений.")
    batch = TerminologyImport(
        id=uuid4(),
        token=receipt,
        created_by=db.info["actor"],
        duplicates=[line.line for line in parsed if line.status == "duplicate"],
        excluded=[line.line for line in parsed if line.status == "excluded"],
    )
    db.add(batch)
    db.flush()
    db.info["object_id"] = batch.id
    for entry in entries:
        entry.import_id = batch.id
        entry.created_by = batch.created_by
    for aliases in (False, True):
        db.add_all(e for e in entries if bool(e.alias) == aliases)
        db.flush()
    if publish:
        publish_own(db, rows, entries, batch.id)
    return _summary(batch, entries)


@router.post(IMPORTS + "/preview")
def preview(db: Database, file: UploadFile, edits: Annotated[str, Form()] = "{}"):
    return _plan(db, file, edits)


@router.post(IMPORTS, status_code=201)
def submit(
    db: Database,
    file: UploadFile,
    token: Annotated[str, Form(pattern=r"^[a-f0-9]{64}$")],
    confirmed: Annotated[Literal["true"], Form()],
    edits: Annotated[str, Form()] = "{}",
):
    return _plan(db, file, edits, token)


@router.post(IMPORTS + "/publish", status_code=201)
def publish_import(
    db: Database,
    file: UploadFile,
    token: Annotated[str, Form(pattern=r"^[a-f0-9]{64}$")],
    confirmed: Annotated[Literal["true"], Form()],
    edits: Annotated[str, Form()] = "{}",
):
    expert(db)
    return _plan(db, file, edits, token, publish=True)


@router.get(IMPORTS)
def history(db: Database):
    grouped = defaultdict(list)
    for row in db.execute(
        select(
            TerminologyProposal.id,
            TerminologyProposal.import_id,
            TerminologyProposal.status,
            TerminologyProposal.version,
        ).where(TerminologyProposal.import_id.is_not(None))
    ):
        grouped[row.import_id].append(row)
    batches = db.scalars(
        select(TerminologyImport).order_by(TerminologyImport.created_at.desc(), TerminologyImport.id)
    )
    return [_summary(b, grouped[b.id]) for b in batches]


@router.get(IMPORTS + "/{batch_id}")
def detail(batch_id: UUID, db: Database):
    return _detail(*_load(db, batch_id))


@router.post(IMPORTS + "/{batch_id}/decision")
def decision(batch_id: UUID, body: Selection, db: Database):
    from ..terminology_snapshots import save_snapshot

    expert(db)
    batch, entries, rows = _load(db, batch_id, body.revision)
    ids = set(body.ids)
    selected = [e for e in entries if e.id in ids]
    if len(selected) != len(body.ids):
        raise HTTPException(409, "Проверьте строки выбранной партии.")
    if body.status == "approved":
        save_snapshot(db, rows, "baseline", None)
    moderate(db, rows, selected, body.status, body.codes)
    db.flush()
    if body.status == "approved":
        save_snapshot(db, rows, "approve", batch_id)
    return _detail(batch, entries, rows)


@router.post(IMPORTS + "/{batch_id}/rollback")
def rollback(batch_id: UUID, body: Revision, db: Database):
    from ..terminology_snapshots import save_snapshot

    expert(db)
    batch, entries, rows = _load(db, batch_id, body.revision)
    if _dependencies(batch, entries, rows):
        raise HTTPException(409, "Откат затронет синонимы из других источников. Сначала проверьте их.")
    if not any(e.status in {"pending", "approved"} for e in entries):
        raise HTTPException(409, "В партии уже нет действующих или ожидающих предложений.")
    published = any(e.status == "approved" for e in entries)
    if published:
        save_snapshot(db, rows, "baseline", None)
    now = datetime.now(UTC)
    load_versions(db, entries)
    for entry in entries:
        if entry.status in {"pending", "approved"}:
            change_status(db, entry, "revoked" if entry.status == "approved" else "rejected", now)
    batch.rolled_back_at = now
    batch.rolled_back_by = db.info["actor"]
    db.flush()
    if published:
        save_snapshot(db, rows, "rollback", batch_id)
    return _detail(batch, entries, rows)
