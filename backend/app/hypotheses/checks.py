"""Фоновая сверка публичных КР. Одна зафиксированная попытка на физическую страницу."""

import asyncio
import logging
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
from .printed_pages import read_layers, verified_original
from .reconciliation import check_structure, link_continuations, refresh_addition_order
from .review_plan import (
    awaiting_decision,
    finalize_publication,
    findings,
    insert_point,
    passage_metadata,
    projected_document,
    remaining,
    summary,
)

__all__ = [
    "ACTIVE", "LEASE", "awaiting_decision", "check_structure", "config", "consent_revision",
    "finalize_publication", "findings", "insert_point", "link_continuations", "outdated",
    "passage_metadata", "projected_document", "refresh_addition_order", "remaining", "run_next", "summary", "work",
]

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
    """Учесть согласие на сканы и возможное повторное чтение подписи."""
    from hashlib import sha256

    previous = route_revision(route)
    if not previous or route.local:
        return previous
    return sha256(("guideline-images:grade-verification:" + previous).encode()).hexdigest()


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

    def may_verify_grade():
        # Между платными вызовами эксперт мог остановить сверку, а права
        # или маршрут могли измениться. Проверка не держит транзакцию при запросе.
        with factory.begin() as session:
            current = session.get(GuidelineCheck, key)
            return bool(
                current and current.status == "running" and not current.published_id
                and current.progress.get("attempt") == attempt
                and current.updated_at > datetime.now(UTC) - LEASE
                and not _permitted(session, current, route_for("guideline"))
            )

    try:
        result = compare_page(
            pdf,
            page,
            snapshot,
            gateway,
            scans=scans,
            evidence=evidence,
            verified_public=scans and verified_original(pdf, edition_id),
            permitted=may_verify_grade,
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
            for issue in progress.get("pdf_issues", []):
                if issue["page"] != page or issue["reason"] == "unreadable" and evidence.get("visual"):
                    continue
                quote = issue.get("quote", "")
                if any(
                    r["kind"] == "page" and (not quote or r.get("quote") == quote)
                    or (quote and r["kind"] == "addition" and r["candidate"]["text"] in quote)
                    for r in result
                ):
                    continue
                result.append({"kind": "page", "reason": issue["reason"], "quote": quote, "parser": True})
            progress["results"] = {**progress["results"], str(page): result}
            if any(row.get("parser") and row.get("reason") == "source" for row in result):
                progress = link_continuations(snapshot, progress)
            if evidence.get("visual"):
                progress["visual_pages"] = sorted({*progress.get("visual_pages", []), page})
            if evidence.get("continuations"):
                progress["continuations"] = {**progress.get("continuations", {}), **evidence["continuations"]}
            if evidence.get("split_pages"):
                progress["split_pages"] = {**progress.get("split_pages", {}), **evidence["split_pages"]}
        if len(progress["results"]) == check.pages:
            try:
                layers = read_layers(pdf, 1, check.pages)
                progress = check_structure(snapshot, layers, progress, pdf=pdf)
            except (ValueError, RuntimeError, IndexError, KeyError):
                # Проблема дополнительной сверки не должна терять уже обработанную страницу.
                progress["structure_incomplete"] = True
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
