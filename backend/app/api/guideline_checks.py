"""Вычитка всего документа. Только эксперт инициирует сверку и принимает правки."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import ValidationError

from ..auth.access import Database
from ..hypotheses.checks import (
    ACTIVE,
    LEASE,
    findings,
)
from ..hypotheses.finding_locations import finding_locations
from ..hypotheses.import_guidelines import MAX_BYTES
from ..hypotheses.printed_pages import render_page
from .guideline_access import _check, _expert
from .guideline_decisions import _apply_projection, _new_draft, record_decision
from .guideline_drafts import store_draft
from .guideline_reports import check_summaries, library_checks, review_report
from .guideline_requests import Control, Start
from .guideline_requests import Decision as DecisionBody
from .guideline_scan import _confirm, queue

__all__ = ["_apply_projection", "router"]

router = APIRouter(prefix="/api/guidelines/checks", tags=["Сверка рекомендаций"])


# Полное имя модели входит в ссылку OpenAPI из-за совпадений имён у разных маршрутов.
class Decision(DecisionBody):
    pass


@router.get("")
def checks(db: Database):
    _expert(db)
    return library_checks(db)


@router.post("")
def start(
    db: Database,
    request: Annotated[str, Form(max_length=2048)],
    source: Annotated[UploadFile | None, File()] = None,
):
    _expert(db)
    try:
        body = Start.model_validate_json(request)
    except ValidationError:
        raise HTTPException(422, "Проверьте параметры сверки.") from None
    return queue(db, body, source.file.read(MAX_BYTES + 1) if source else None)


@router.get("/{check_id}")
def report(check_id: UUID, db: Database):
    return review_report(db, _check(db, check_id))


@router.get("/{check_id}/pages/{number}")
def page(check_id: UUID, number: int, db: Database):
    check = _check(db, check_id)
    if not 1 <= number <= check.pages or not (check.owner_id == db.info["account_id"] or check.published_id):
        raise HTTPException(404, "Страница недоступна.")
    try:
        data, _ = render_page(check.pdf, number)
    except Exception:  # noqa: BLE001 — не раскрываем исключения рендерера
        raise HTTPException(422, "Не удалось показать страницу.") from None
    return Response(data, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})


@router.get("/{check_id}/locations/{key}")
def locations(check_id: UUID, key: str, db: Database):
    check = _check(db, check_id)
    if check.owner_id != db.info["account_id"] and not check.published_id:
        raise HTTPException(404, "Замечание недоступно.")
    row = next((item for item in findings(check, include_evidence=False) if item["key"] == key), None)
    if not row:
        raise HTTPException(404, "Замечание недоступно.")
    return finding_locations(check, row)


@router.post("/{check_id}/control")
def control(check_id: UUID, body: Control, db: Database):
    check = _check(db, check_id, write=True)
    if body.action == "pause":
        if check.status not in ACTIVE:
            raise HTTPException(409, "Сверка уже остановлена.")
        check.status = "paused"
    else:
        check.route = _confirm(body)
        if check.status not in {"paused", "partial"} or (
            check.progress.get("inflight") and check.updated_at > datetime.now(UTC) - LEASE
        ):
            raise HTTPException(409, "Дождитесь окончания текущей страницы.")
        check.progress = {
            **{
                key: value
                for key, value in check.progress.items()
                if key not in {"attempt", "inflight", "problem"}
            },
            "failures": {},
            "scans": True,
            "last_decision": check.progress.get("last_decision", check.updated_at.isoformat()),
        }
        check.status = "queued"
        check.updated_at = datetime.now(UTC)
    return check_summaries(db, [check])[0]


@router.post("/{check_id}/draft")
def linked_draft(check_id: UUID, db: Database):
    check = _check(db, check_id, write=True)
    if not check.draft_id:
        check.draft_id = store_draft(db, _new_draft(db, check)).id
    db.info["object_id"] = check.id
    return {"id": check.draft_id}


@router.post("/{check_id}/decision")
def decide(check_id: UUID, body: Decision, db: Database):
    check = _check(db, check_id, write=True)
    record_decision(db, check, body)
    return review_report(db, check)
