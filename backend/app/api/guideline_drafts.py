"""Проверка оснований редакции, чтение и запись личного черновика."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from ..auth.access import Database
from ..hypotheses.editions import basis, document
from ..hypotheses.import_guidelines import Guideline, parse_document
from ..hypotheses.passage_sources import source_metadata
from ..hypotheses.review_plan import passage_metadata
from ..models import GuidelineCheck, GuidelineDraft
from .guideline_access import _draft, _edition, _expert, _lock_check_links
from .guideline_requests import Discard, Draft, Import


def _check_document(doc: Guideline) -> Guideline:
    try:
        return parse_document(doc.model_dump_json(exclude_none=True).encode(), "source.json")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _check_basis(db: Database, body: Draft | Import):
    current = basis(db, body.document.id)
    if current != {"previous": body.previous, "revision": body.revision}:
        raise HTTPException(
            409, "Публикация изменилась. Сохраните свою копию и сверьте её с действующей редакцией."
        )
    if "\x00" in body.reason or not body.reason.strip() and body.reason:
        raise HTTPException(422, "Проверьте причину изменения.")
    if body.kind == "import":
        if body.source_edition is not None:
            raise HTTPException(422, "Для загрузки файла не выбирайте исходную редакцию.")
        return
    if not body.source_edition:
        raise HTTPException(422, "Выберите исходную редакцию.")
    source = _edition(db, body.source_edition)
    editing = body.kind == "edit"
    if source.guideline_id != body.document.id or editing != (source.id == body.previous):
        raise HTTPException(409, "Проверьте исходную редакцию рекомендации.")
    canonical = document(source)
    if isinstance(body, Draft) and canonical != body.original:
        raise HTTPException(409, "Исходная копия отличается от опубликованной.")
    if not editing:
        if canonical != body.document:
            raise HTTPException(409, "При восстановлении нельзя менять архивную редакцию.")
        return
    if canonical.version != body.document.version:
        raise HTTPException(422, "Для смены официальной редакции загрузите новый документ.")
    if (canonical.source_file, canonical.pages) != (body.document.source_file, body.document.pages):
        raise HTTPException(
            422, "Имя файла и число страниц берутся из оригинала. Для другого файла загрузите новую редакцию."
        )
    lookup = {item.id: item for item in canonical.items}
    for item in body.document.items:
        old = lookup.get(item.id)
        if old is None:
            if item.source_section is not None:
                raise HTTPException(422, "У нового пункта нет исходного заголовка.")
            continue
        original = old.source_section or (old.section if old.section != item.section else None)
        if item.source_section is not None and item.source_section != original:
            raise HTTPException(422, "Исходный заголовок пункта нельзя подменять.")
        item.source_section = original


def draft_view(db: Database, row: GuidelineDraft, include_sources: bool) -> dict:
    view = {"id": row.id, "version": row.version, "updated_at": row.updated_at, **row.payload}
    if not include_sources:
        return view
    check = db.scalar(select(GuidelineCheck).filter_by(draft_id=row.id, owner_id=row.owner_id))
    doc = row.payload["document"]
    if check:
        boundaries, spans = passage_metadata(check, doc["items"])
        info = {"section_boundaries": boundaries, "continuations": spans}
    else:
        info = source_metadata(doc, row.original_pdf)
    return {**view, **info}


def store_draft(db: Database, body: Draft) -> GuidelineDraft:
    _expert(db)
    if (body.id is None) != (body.version is None):
        raise HTTPException(422, "Для изменения черновика укажите его номер и версию.")
    _check_document(body.document)
    _check_document(body.original)
    if body.original.id != body.document.id:
        raise HTTPException(422, "Код оригинала и правок должен совпадать.")
    if not set(body.reviewed_ids).issubset({i.id for i in body.document.items}) or len(
        set(body.reviewed_ids)
    ) != len(body.reviewed_ids):
        raise HTTPException(422, "Проверьте номера сверенных пунктов.")
    db.execute(text("LOCK TABLE guideline_edition IN SHARE MODE"))
    _check_basis(db, body)
    payload = body.model_dump(mode="json", exclude={"id", "version"})
    if not payload["pdf_issues"]:
        payload.pop("pdf_issues")
    elif any(issue.page > body.original.pages for issue in body.pdf_issues):
        raise HTTPException(422, "Проверьте страницы замечаний к оригиналу PDF.")
    else:
        payload["pdf_issues"] = [issue.model_dump(exclude_none=True) for issue in body.pdf_issues]
    if body.id:
        row = _draft(db, body.id, body.version)
        # Диагностика относится к исходному PDF. Правка разметки её не отменяет.
        if row.payload.get("pdf_issues"):
            payload["pdf_issues"] = row.payload["pdf_issues"]
        if any(
            row.payload.get(k) != payload.get(k)
            for k in ("kind", "original", "previous", "revision", "source_edition")
        ):
            raise HTTPException(409, "Нельзя заменить оригинал или основание черновика.")
        row.version += 1
    else:
        row = GuidelineDraft(
            id=uuid4(),
            owner_id=db.info["account"].id,
            version=1,
            guideline_id=body.document.id,
            kind=body.kind,
        )
        if body.kind == "edit":
            row.original_pdf = _edition(db, body.source_edition).original_pdf
        db.add(row)
    row.title = body.document.title
    row.payload = payload
    row.updated_at = datetime.now(UTC)
    db.info["object_id"] = row.id
    db.flush()
    return row


def remove_draft(draft_id: UUID, body: Discard, db: Database):
    _expert(db)
    _lock_check_links(db)
    check = db.scalar(
        select(GuidelineCheck).filter_by(draft_id=draft_id, owner_id=db.info["account_id"]).with_for_update()
    )
    draft = _draft(db, draft_id, body.version, payload=False)
    if check:
        if check.status in {"queued", "running"} or check.progress.get("inflight"):
            raise HTTPException(409, "Приостановите сверку и дождитесь окончания текущей страницы.")
        if check.edition_id is None:
            db.delete(check)
        else:
            check.draft_id = None
            check.updated_at = datetime.now(UTC)
            check.progress = {
                **check.progress,
                "last_decision": check.updated_at.isoformat(),
                "decisions": {
                    key: value
                    for key, value in check.progress.get("decisions", {}).items()
                    if value["action"] != "apply"
                },
            }
        db.flush()
    db.delete(draft)
