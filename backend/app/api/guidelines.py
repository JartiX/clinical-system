"""Эксперт проверяет полный текст перед сменой действующей редакции."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.orm import undefer

from ..auth.access import Database
from ..hypotheses.editions import basis, document, history
from ..hypotheses.guideline_exchange import export_csv, parse_csv
from ..hypotheses.import_guidelines import MAX_BYTES, Guideline, install, parse_document
from ..hypotheses.passage_sources import source_metadata
from ..hypotheses.printed_pages import check_pdf, render_page
from ..hypotheses.review_plan import passage_metadata
from ..hypotheses.section_context import edition_boundaries
from ..models import GuidelineCheck, GuidelineDraft, GuidelineEdition

router = APIRouter(prefix="/api/guidelines", tags=["Клинические рекомендации"])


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


def _download(content: bytes, filename: str, media_type="text/csv; charset=utf-8"):
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/template.csv")
def template():
    return _download(export_csv(), "guideline-template.csv")


@router.get("/editions/{edition_id}/export.csv")
def export_edition(edition_id: str, db: Database):
    doc = document(_edition(db, edition_id))
    return _download(export_csv(doc), doc.id + ".csv")


@router.get("/editions/{edition_id}/export.json")
def export_original(edition_id: str, db: Database):
    doc = document(_edition(db, edition_id), raw=True)
    return _download(
        doc.model_dump_json(exclude_none=True, indent=2).encode(), doc.id + ".json", "application/json"
    )


@router.get("/editions/{edition_id}")
def get_edition(edition_id: str, db: Database, include_sources: bool = False):
    edition = _edition(db, edition_id)
    doc = document(edition)
    return {
        "edition_id": edition.id, "document": doc, **basis(db, edition.guideline_id),
        **(source_metadata(doc.model_dump(), edition.original_pdf) if include_sources else {}),
    }


@router.get("/editions/{edition_id}/section-boundaries")
def read_section_boundaries(edition_id: str, db: Database):
    """Вернуть разметку для чтения опубликованной редакции без доступа к черновикам."""
    edition = _edition(db, edition_id)
    size = db.scalar(
        select(func.octet_length(GuidelineEdition.original_pdf)).where(GuidelineEdition.id == edition.id)
    )
    return edition_boundaries(edition, size)


@router.get("/{guideline_id}/history")
def publication_history(guideline_id: str, db: Database):
    if not guideline_id.startswith("KR") or not guideline_id[2:].isdigit() or len(guideline_id) > 14:
        raise HTTPException(422, "Проверьте код рекомендации.")
    return history(db, guideline_id)


@router.post("/preview")
def preview(
    db: Database,
    file: Annotated[UploadFile, File()],
    guideline_code: Annotated[str, Form()] = "",
    title: Annotated[str, Form()] = "",
    version: Annotated[str, Form()] = "",
    check_revision: Annotated[str, Form(max_length=64)] = "",
    public_pdf: Annotated[bool, Form()] = False,
    keep_original: Annotated[bool, Form()] = False,
    original_pdf: Annotated[UploadFile | None, File()] = None,
    include_sources: bool = False,
):
    _expert(db)
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(422, "Файл больше 16 МиБ")
    name = file.filename or ""
    issues = []
    try:
        if name.lower().endswith(".pdf"):
            from ..hypotheses.pdf import inspect_pdf

            pages, items, issues = inspect_pdf(data)
            if not items:
                page = issues[0]["page"]
                raise ValueError(
                    f"Страница {page}: не удалось выделить ни одного пункта. "
                    "Проверьте текстовый слой PDF, номера разделов и подписи УУР/УДД."
                )
            if len(issues) > 10_000:
                raise ValueError("Слишком много неоднозначных фрагментов. Проверьте текстовый слой PDF.")
            doc = _check_document(Guideline(
                id=guideline_code.strip(), title=title.strip(), version=version.strip(),
                source_file=guideline_code.strip() + ".pdf", pages=pages, items=items,
            ))
        elif name.lower().endswith(".csv"):
            doc = parse_csv(data)
        elif name.lower().endswith(".json"):
            doc = parse_document(data, name)
        else:
            raise ValueError("Выберите PDF, JSON или CSV одной клинической рекомендации")
    except ValidationError as exc:
        raise HTTPException(422, "Проверьте код, название и редакцию документа") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    preview = {"document": doc, **basis(db, doc.id)}

    def with_sources(pdf):
        return source_metadata(doc.model_dump(), pdf) if include_sources else {}

    if issues:
        preview["pdf_issues"] = issues
    if check_revision or keep_original:
        from .guideline_checks import Start, queue

        if not public_pdf:
            raise HTTPException(422, "Подтвердите, что это публичная рекомендация без данных пациентов.")
        if not name.lower().endswith(".pdf"):
            if not original_pdf:
                raise HTTPException(422, "Приложите исходную рекомендацию в PDF.")
            data = original_pdf.file.read(MAX_BYTES + 1)
        if not check_revision:
            try:
                check_pdf(data, doc.pages)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        draft = save_draft(Draft(**preview, kind="import", original=doc), db)
        if not check_revision:
            _draft(db, draft["id"]).original_pdf = data
            return {**preview, "draft_id": draft["id"], **with_sources(data)}
        body = Start(
            draft_id=draft["id"],
            draft_version=draft["version"],
            route_revision=check_revision,
            confirmed=True,
        )
        result = queue(db, body, data)
        if result["draft_id"] != draft["id"]:
            db.delete(_draft(db, draft["id"]))
        return {**preview, "check": result, **with_sources(data)}
    return {**preview, **with_sources(data if name.lower().endswith(".pdf") else None)}


class PdfIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(strict=True, gt=0, le=1000)
    reason: Literal["missing", "source", "boundary", "metadata", "unreadable"]
    quote: str | None = Field(default=None, max_length=550, pattern=r"^[^\x00]*$")


class Basis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: str | None = Field(max_length=32)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    document: Guideline
    source_edition: str | None = Field(default=None, max_length=32)
    reason: str = Field(default="", max_length=500)
    pdf_issues: list[PdfIssue] = Field(default_factory=list, max_length=10000)


class Draft(Basis):
    kind: Literal["edit", "import"]
    id: UUID | None = None
    version: int | None = Field(default=None, strict=True, ge=1)
    original: Guideline
    reviewed_ids: list[str] = Field(default_factory=list, max_length=10000)


class Import(Basis):
    verified: StrictBool
    confirm_incomplete_check: StrictBool = False
    confirm_not_stated: StrictBool = False
    confirm_pdf_issues: StrictBool = False
    kind: Literal["edit", "import", "restore"] = "import"
    draft_id: UUID | None = None
    draft_version: int | None = Field(default=None, strict=True, ge=1)


class Discard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(strict=True, ge=1)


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


def _draft(db: Database, draft_id: UUID, version: int | None = None) -> GuidelineDraft:
    query = (
        select(GuidelineDraft)
        .options(undefer(GuidelineDraft.payload))
        .where(GuidelineDraft.id == draft_id, GuidelineDraft.owner_id == db.info["account"].id)
    )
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


def _draft_view(db: Database, row: GuidelineDraft, include_sources: bool) -> dict:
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


@router.get("/drafts")
def drafts(db: Database):
    _expert(db)
    return list(
        db.execute(
            select(
                GuidelineDraft.id,
                GuidelineDraft.version,
                GuidelineDraft.updated_at,
                GuidelineDraft.guideline_id,
                GuidelineDraft.title,
                GuidelineDraft.kind,
            )
            .where(GuidelineDraft.owner_id == db.info["account"].id)
            .order_by(GuidelineDraft.updated_at.desc(), GuidelineDraft.id)
        ).mappings()
    )


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: UUID, db: Database, include_sources: bool = False):
    _expert(db)
    return _draft_view(db, _draft(db, draft_id), include_sources)


@router.get("/originals/{target_id}/pages/{number}")
def original_page(target_id: str, number: int, db: Database):
    _expert(db)
    if ":" in target_id:
        target = _edition(db, target_id)
    else:
        try:
            target = _draft(db, UUID(target_id))
        except ValueError:
            raise HTTPException(404, "Черновик недоступен.") from None
    if not target.original_pdf:
        raise HTTPException(404, "Оригинал не прикреплён.")
    try:
        image, _ = render_page(target.original_pdf, number)
    except Exception:  # noqa: BLE001 — внутренние ошибки PDF не выводим
        raise HTTPException(422, "Не удалось показать страницу.") from None
    return Response(image, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})


@router.post("/drafts")
def save_draft(body: Draft, db: Database, include_sources: bool = False):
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
    return _draft_view(db, row, include_sources)


def _lock_check_links(db):
    # Начало сверки и удаление черновика должны видеть одну и ту же привязку.
    # Блокировка таблицы сверок мешала фиксации результата уже взятой страницы.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('guideline_check_links'))"))


@router.post("/drafts/{draft_id}/discard", status_code=204)
def discard_draft(draft_id: UUID, body: Discard, db: Database):
    _expert(db)
    _lock_check_links(db)
    check = db.scalar(select(GuidelineCheck).filter_by(draft_id=draft_id).with_for_update())
    draft = _draft(db, draft_id, body.version)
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


@router.post("/import")
def publish(body: Import, db: Database):
    _expert(db)
    if body.verified is not True:
        raise HTTPException(422, "Сначала сверьте пункты с исходным документом.")
    if not body.confirm_not_stated and any(p.udd == "not_stated" for p in body.document.items):
        raise HTTPException(422, "Сверьте с оригиналом и подтвердите пункты, для которых УДД не указан.")
    if (body.draft_id is None) != (body.draft_version is None):
        raise HTTPException(422, "Проверьте версию черновика.")
    _check_document(body.document)
    db.execute(text("LOCK TABLE guideline_edition IN SHARE ROW EXCLUSIVE MODE"))
    _check_basis(db, body)
    doc = _check_document(body.document)
    draft = None
    check = None
    if body.draft_id:
        check = db.scalar(select(GuidelineCheck).filter_by(draft_id=body.draft_id).with_for_update())
        draft = _draft(db, body.draft_id, body.draft_version)
        if (
            draft.guideline_id != doc.id
            or draft.kind != body.kind
            or draft.payload["revision"] != body.revision
            or draft.payload["source_edition"] != body.source_edition
        ):
            raise HTTPException(409, "Черновик относится к другой публикации.")
        if check and (check.status in {"running", "queued"} or check.progress.get("inflight")):
            raise HTTPException(409, "Дождитесь окончания сверки или приостановите её перед публикацией.")
        if check:
            from ..hypotheses.checks import awaiting_decision, findings, remaining

            if any(awaiting_decision(finding) for finding in findings(check)):
                raise HTTPException(409, "Разберите оставшиеся замечания в очереди сверки перед публикацией.")
            if remaining(check) and not body.confirm_incomplete_check:
                raise HTTPException(
                    409,
                    "Остались несверенные страницы. Завершите сверку или подтвердите публикацию с пропусками.",
                )
        if Guideline.model_validate(draft.payload["document"]) != doc:
            raise HTTPException(
                409, "Правки отличаются от сохранённой копии. Сохраните черновик перед публикацией."
            )
    # Решения по полному отчёту уже учитывают замечания начального разбора.
    if (
        (body.pdf_issues or (draft and draft.payload.get("pdf_issues")))
        and not body.confirm_pdf_issues and (not check or remaining(check))
    ):
        raise HTTPException(422, "Сверьте с оригиналом и подтвердите замечания начального разбора PDF.")
    if body.kind == "restore":
        doc = document(_edition(db, body.source_edition), raw=True)
    elif body.previous and doc == document(_edition(db, body.previous)):
        if draft and (check or draft.original_pdf):
            attached = check.pdf if check else draft.original_pdf
            original = _edition(db, body.previous)
            if original.original_pdf is None:
                original.original_pdf = attached
            elif original.original_pdf != attached:
                raise HTTPException(409, "У действующей редакции уже есть другой оригинал.")
            if check:
                from ..hypotheses.checks import finalize_publication

                finalize_publication(check, doc, body.previous)
            db.delete(draft)
        return {"count": len(doc.items), "changed": False}
    if (body.previous or "kind" in body.model_fields_set or body.reason) and len(body.reason.strip()) < 3:
        raise HTTPException(422, "Укажите причину публикации.")
    try:
        count = install(db, [doc], kind=body.kind, reason=body.reason.strip() or None)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    published = basis(db, doc.id)["previous"]
    target = _edition(db, published)
    if target.original_pdf is None:
        if check:
            target.original_pdf = check.pdf
        elif draft and draft.original_pdf:
            target.original_pdf = draft.original_pdf
        elif body.source_edition:
            target.original_pdf = _edition(db, body.source_edition).original_pdf
    if draft:
        if check:
            from ..hypotheses.checks import finalize_publication

            finalize_publication(check, doc, published)
        db.delete(draft)
    return {"count": count, "changed": body.previous != published}
