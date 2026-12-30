"""Исходный документ, первичный разбор и постановка публичного PDF на сверку."""

from hashlib import sha256

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import or_, select, text

from ..assistant.plans import digest
from ..hypotheses.checks import (
    config,
)
from ..hypotheses.editions import basis, document
from ..hypotheses.guideline_exchange import parse_csv
from ..hypotheses.import_guidelines import (
    MAX_BYTES,
    Guideline,
    parse_document,
)
from ..hypotheses.passage_sources import source_metadata
from ..hypotheses.printed_pages import check_pdf
from ..models import GuidelineCheck
from .guideline_access import _draft, _edition, _lock_check_links
from .guideline_drafts import _check_document, store_draft
from .guideline_reports import check_summaries
from .guideline_requests import Draft, Start


def _parse_source(data, name, guideline_code, title, version):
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
            doc = _check_document(
                Guideline(
                    id=guideline_code.strip(),
                    title=title.strip(),
                    version=version.strip(),
                    source_file=guideline_code.strip() + ".pdf",
                    pages=pages,
                    items=items,
                )
            )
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
    return doc, issues


def prepare_preview(
    db,
    file,
    guideline_code,
    title,
    version,
    check_revision,
    public_pdf,
    keep_original,
    original_pdf,
    include_sources,
):
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(422, "Файл больше 16 МиБ")
    name = file.filename or ""
    doc, issues = _parse_source(data, name, guideline_code, title, version)
    preview = {"document": doc, **basis(db, doc.id)}

    def with_sources(pdf):
        return source_metadata(doc.model_dump(), pdf) if include_sources else {}

    if issues:
        preview["pdf_issues"] = issues
    if check_revision or keep_original:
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
        draft = store_draft(db, Draft(**preview, kind="import", original=doc))
        if not check_revision:
            draft.original_pdf = data
            return {**preview, "draft_id": draft.id, **with_sources(data)}
        body = Start(
            draft_id=draft.id,
            draft_version=draft.version,
            route_revision=check_revision,
            confirmed=True,
        )
        result = queue(db, body, data)
        if result["draft_id"] != draft.id:
            db.delete(draft)
        return {**preview, "check": result, **with_sources(data)}
    return {**preview, **with_sources(data if name.lower().endswith(".pdf") else None)}


def _confirm(body):
    route = config()
    if not body.confirmed or not route["revision"] or route["revision"] != body.route_revision:
        raise HTTPException(409, "Проверьте доступность и маршрут модели, затем подтвердите отправку заново.")
    return route["revision"]


def queue(db, body: Start, pdf: bytes | None):
    route = _confirm(body)
    if bool(body.edition_id) == bool(body.draft_id) or bool(body.draft_id) != bool(body.draft_version):
        raise HTTPException(422, "Выберите одну публикацию или сохранённый черновик.")
    db.execute(text("LOCK TABLE guideline_edition IN SHARE MODE"))
    _lock_check_links(db)
    if body.edition_id:
        edition = _edition(db, body.edition_id)
        if not edition.is_current:
            raise HTTPException(409, "Выберите действующую редакцию.")
        doc = document(edition)
        stored = edition.original_pdf
    else:
        draft = _draft(db, body.draft_id, body.draft_version)
        doc = Guideline.model_validate(draft.payload["document"])
        stored = draft.original_pdf
        if basis(db, doc.id)["revision"] != draft.payload["revision"]:
            raise HTTPException(
                409, "Публикация изменилась. Сначала сверьте черновик с действующей редакцией."
            )
    if pdf is None:
        pdf = stored
    elif stored is not None and stored != pdf:
        raise HTTPException(409, "У этой редакции уже есть другой оригинал. Откройте её заново.")
    if pdf is None:
        raise HTTPException(422, "У этой редакции сохранён только текст. Приложите оригинал в PDF.")
    try:
        check_pdf(pdf, doc.pages)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    issues = [] if body.edition_id else draft.payload.get("pdf_issues", [])
    return _schedule(db, body, doc, pdf, route, issues)


def _schedule(db, body, doc, pdf, route, issues):
    """Повторное подтверждение того же источника не создаёт вторую очередь."""
    snapshot = doc.model_dump(mode="json")
    fingerprint = digest(sha256(pdf).hexdigest(), snapshot)
    target = (
        or_(GuidelineCheck.edition_id == body.edition_id, GuidelineCheck.published_id == body.edition_id)
        if body.edition_id
        else GuidelineCheck.draft_id == body.draft_id
    )
    row = db.scalar(select(GuidelineCheck).where(target))
    if not row:
        row = db.scalar(select(GuidelineCheck).filter_by(fingerprint=fingerprint))
    if row:
        if row.fingerprint != fingerprint:
            raise HTTPException(409, "Для этой редакции уже есть сверка. Откройте её в библиотеке.")
        if not row.edition_id and not row.published_id and row.owner_id != db.info["account_id"]:
            raise HTTPException(409, "Документ уже отправлен на сверку другим экспертом.")
    else:
        row = GuidelineCheck(
            owner_id=db.info["account_id"],
            edition_id=body.edition_id,
            draft_id=body.draft_id,
            fingerprint=fingerprint,
            pdf=pdf,
            snapshot=snapshot,
            route=route,
            status="queued",
            pages=doc.pages,
            progress={
                "results": {},
                "decisions": {},
                "failures": {},
                "scans": True,
                "pdf_issues": issues,
            },
        )
        db.add(row)
        db.flush()
        row.progress = {**row.progress, "last_decision": row.updated_at.isoformat()}
    db.info["object_id"] = row.id
    return check_summaries(db, [row])[0]
