"""Фоновая сверка публичных КР. Одна зафиксированная попытка на физическую страницу."""

import asyncio
import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, or_, select

from ..db import SessionLocal
from ..model_gateway import Gateway, GatewayError, route_for, route_revision
from ..models import (
    Account,
    GuidelineCall,
    GuidelineCheck,
    GuidelineDraft,
    GuidelineEdition,
)
from .comparison import compare_page
from .editions import basis
from .printed_pages import verified_original

logger = logging.getLogger(__name__)
ACTIVE = {"queued", "running"}
LEASE = timedelta(minutes=5)


def config():
    route = route_for("guideline")
    return {
        "route": ("local" if route.local else "openrouter") if route else None,
        "revision": consent_revision(route),
    }


def consent_revision(route):
    """Старое подтверждение не включало передачу изображений без текстового слоя."""
    from hashlib import sha256

    previous = route_revision(route)
    if not previous or route.local:
        return previous
    return sha256(("guideline-images:" + previous).encode()).hexdigest()


def remaining(check):
    return [n for n in range(1, check.pages + 1) if str(n) not in check.progress["results"]]


def findings(check):
    for page, result in sorted(check.progress["results"].items(), key=lambda entry: int(entry[0])):
        for index, finding in enumerate(result):
            key = page + "-" + str(index)
            yield {**finding, "key": key, "page": int(page), "decision": check.progress["decisions"].get(key)}


def summary(check, actor):
    pending = [row for row in findings(check) if not row["decision"]]
    owned = check.owner_id == actor
    return {
        "id": check.id,
        "edition_id": check.edition_id,
        "published_id": check.published_id,
        "draft_id": check.draft_id if owned else None,
        "owned": owned,
        "status": check.status,
        "pages": check.pages,
        "done": len(check.progress["results"]),
        "pending": len(pending),
        "points": dict(Counter(row["id"] for row in pending if row.get("id"))),
        "changed": check.progress.get("changed", False),
        "problem": check.progress.get("problem"),
        "inflight": check.progress.get("inflight"),
        "failures": check.progress["failures"],
        "updated_at": check.progress.get("last_decision", check.updated_at),
    }


def outdated(db, check):
    if check.edition_id:
        edition = db.get(GuidelineEdition, check.edition_id)
        if not edition or not edition.is_current:
            return "edition"
    if check.draft_id:
        draft = db.get(GuidelineDraft, check.draft_id)
        if (
            not draft
            or draft.owner_id != check.owner_id
            or basis(db, draft.guideline_id)["revision"] != draft.payload["revision"]
        ):
            return "draft"
    elif not check.edition_id:
        return "draft"
    return None


def _permitted(db, check, route):
    user = db.get(Account, check.owner_id)
    if not user or not user.active or user.role != "expert":
        return "access"
    expected = consent_revision(route) if check.progress.get("scans") else route_revision(route)
    if not check.route or check.route != expected:
        return "route"
    return outdated(db, check)


def _claim(factory):
    with factory.begin() as db:
        now = datetime.now(UTC)
        inflight = GuidelineCheck.progress.has_key("inflight")
        check = db.scalar(
            select(GuidelineCheck)
            .where(GuidelineCheck.published_id.is_(None))
            .where(
                or_(
                    and_(GuidelineCheck.status.in_(ACTIVE), ~inflight),
                    and_(
                        GuidelineCheck.status.in_(ACTIVE | {"paused"}),
                        inflight,
                        GuidelineCheck.updated_at <= now - LEASE,
                    ),
                )
            )
            .order_by(GuidelineCheck.updated_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if check is None:
            return None
        progress = dict(check.progress)
        route = route_for("guideline")
        problem = _permitted(db, check, route)
        if progress.pop("inflight", None):
            progress.pop("attempt", None)
            problem = "interrupted"
        if problem:
            check.status = "paused"
            check.progress = {**progress, "problem": problem}
            return None
        pages = [n for n in remaining(check) if str(n) not in progress["failures"]]
        if not pages:
            check.status = "partial" if progress["failures"] else "completed"
            return None
        page = pages[0]
        attempt = str(uuid4())
        check.status = "running"
        check.updated_at = now
        check.progress = {**progress, "inflight": page, "attempt": attempt}
        return (
            check.id,
            page,
            attempt,
            check.pdf,
            check.snapshot,
            db.get(Account, check.owner_id).login,
            route,
            check.edition_id,
            progress.get("scans", False),
        )


def run_next(factory=SessionLocal) -> bool:
    job = _claim(factory)
    if job is None:
        return False
    key, page, attempt, pdf, snapshot, login, route, edition_id, scans = job
    gateway = Gateway(route, "guideline")
    error = None
    evidence = {}
    try:
        result = compare_page(
            pdf,
            page,
            snapshot,
            gateway,
            scans=scans,
            evidence=evidence,
            verified_public=scans and verified_original(pdf, edition_id),
        )
    except GatewayError as exc:
        error = str(exc)
    except ValueError:
        error = "invalid_response"
    except Exception as exc:  # noqa: BLE001 — сбой одного документа не останавливает очередь
        logger.warning("Страница КР не обработана (%s)", type(exc).__name__)
        error = "render"
    with factory.begin() as db:
        for metrics in gateway.calls:
            db.add(GuidelineCall(actor=login, metrics=metrics))
        check = db.get(GuidelineCheck, key, with_for_update=True)
        if not check or check.published_id or check.progress.get("attempt") != attempt:
            return True
        progress = dict(check.progress)
        progress.pop("inflight", None)
        progress.pop("attempt", None)
        now = datetime.now(UTC)
        blocked = (
            "interrupted"
            if check.updated_at <= now - LEASE
            else _permitted(db, check, route_for("guideline"))
        )
        check.updated_at = now
        if blocked:
            check.status = "paused"
            progress["problem"] = blocked
        elif error:
            progress["failures"] = {**progress["failures"], str(page): error}
            if error not in {"privacy", "too_large", "no_layer", "render"}:
                check.status = "paused"
                progress["problem"] = error
        else:
            progress["results"] = {**progress["results"], str(page): result}
            if evidence.get("visual"):
                progress["visual_pages"] = sorted({*progress.get("visual_pages", []), page})
            if evidence.get("continuations"):
                progress["continuations"] = {**progress.get("continuations", {}), **evidence["continuations"]}
        if len(progress["results"]) == check.pages:
            check.status = "completed"
        elif (
            check.status == "running" and len(progress["results"]) + len(progress["failures"]) == check.pages
        ):
            check.status = "partial"
        check.progress = progress
    return True


async def work():
    while True:
        try:
            if await asyncio.to_thread(run_next):
                continue
        except Exception as exc:  # noqa: BLE001 — сбой одного документа не останавливает очередь
            logger.error("Очередь сверки КР недоступна (%s)", type(exc).__name__)
        await asyncio.sleep(2)


def finalize_publication(check, doc, published):
    """Не выдаём новую, вручную изменённую редакцию за целиком сверенную."""
    check.published_id = published
    if remaining(check):
        check.status = "partial"
    check.progress = {**check.progress, "changed": doc.model_dump(mode="json") != projected_document(check)}


def insert_point(items, item):
    position = next((i for i, current in enumerate(items) if current["page"] > item["page"]), len(items))
    items.insert(position, item)


def projected_document(check):
    """Воспроизводим только принятые точечные правки по исходным позициям."""
    from copy import deepcopy

    doc = deepcopy(check.snapshot)
    items = {item["id"]: item for item in doc["items"]}
    edits = [row for row in findings(check) if row["decision"] and row["decision"]["action"] == "apply"]
    additions = [row["decision"]["item"] for row in edits if row["kind"] == "addition"]
    # На одной странице порядок вставки задают присвоенные при принятии номера.
    for item in sorted(additions, key=lambda point: int(point["id"][1:])):
        insert_point(doc["items"], item)
    for row in sorted((edit for edit in edits if edit["kind"] == "edit"), key=lambda x: -x["start"]):
        item = items[row["id"]]
        field = row["field"]
        value = item[field]
        if field in {"section_no", "uur", "udd"}:
            item[field] = int(row["after"]) if field == "udd" else row["after"]
            continue
        if field == "section" and not item.get("source_section") and check.edition_id:
            item["source_section"] = value
        item[field] = value[: row["start"]] + row["after"] + value[row["end"] :]
    return doc
