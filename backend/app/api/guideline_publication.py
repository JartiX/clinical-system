"""Согласование публикации с редакцией, черновиком и завершённой сверкой."""

from fastapi import HTTPException
from sqlalchemy import select, text

from ..auth.access import Database
from ..hypotheses.editions import basis, document
from ..hypotheses.import_guidelines import Guideline
from ..hypotheses.review_plan import (
    awaiting_decision,
    draft_findings,
    finalize_publication,
    remaining,
)
from ..models import GuidelineCheck
from .guideline_access import _draft, _edition, _expert
from .guideline_drafts import _check_basis, _check_document
from .guideline_requests import Import


def publish_edition(body: Import, db: Database, *, install):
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
        check = db.scalar(
            select(GuidelineCheck)
            .filter_by(draft_id=body.draft_id, owner_id=db.info["account_id"])
            .with_for_update()
        )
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
            if any(
                awaiting_decision(finding)
                for finding in draft_findings(
                    check, draft.payload["document"]["items"], include_evidence=False
                )
            ):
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
        and not body.confirm_pdf_issues
        and (not check or remaining(check))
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
            finalize_publication(check, doc, published)
        db.delete(draft)
    return {"count": count, "changed": body.previous != published}
