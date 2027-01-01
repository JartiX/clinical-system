"""Эксперт проверяет полный текст перед сменой действующей редакции."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import func, select

from ..auth.access import Database
from ..hypotheses.editions import basis, document, history
from ..hypotheses.guideline_exchange import export_csv
from ..hypotheses.import_guidelines import install
from ..hypotheses.passage_sources import source_metadata
from ..hypotheses.printed_pages import render_page
from ..hypotheses.section_context import edition_boundaries
from ..models import GuidelineDraft, GuidelineEdition
from .guideline_access import _draft, _edition, _expert
from .guideline_drafts import draft_view, remove_draft, store_draft
from .guideline_publication import publish_edition
from .guideline_requests import Discard, Import
from .guideline_requests import Draft as DraftBody
from .guideline_scan import prepare_preview

router = APIRouter(prefix="/api/guidelines", tags=["Клинические рекомендации"])


# Полное имя модели входит в ссылку OpenAPI из-за совпадений имён у разных маршрутов.
class Draft(DraftBody):
    pass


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
        "edition_id": edition.id,
        "document": doc,
        **basis(db, edition.guideline_id),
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
    return prepare_preview(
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
    )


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
    return draft_view(db, _draft(db, draft_id), include_sources)


@router.get("/originals/{target_id}/pages/{number}")
def original_page(target_id: str, number: int, db: Database):
    _expert(db)
    if ":" in target_id:
        target = _edition(db, target_id)
    else:
        try:
            target = _draft(db, UUID(target_id), payload=False)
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
    return draft_view(db, store_draft(db, body), include_sources)


@router.post("/drafts/{draft_id}/discard", status_code=204)
def discard_draft(draft_id: UUID, body: Discard, db: Database):
    return remove_draft(draft_id, body, db)


@router.post("/import")
def publish(body: Import, db: Database):
    return publish_edition(body, db, install=install)
