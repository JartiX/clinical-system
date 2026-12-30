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
from .comparison import addition_order, compare_page, split_pages
from .editions import basis
from .missing_points import embedded_points, split_comment
from .printed_pages import read_layers, verified_original
from .structure import structure_findings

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


def _rows(check):
    by_page = {}
    for item in check.snapshot["items"]:
        by_page.setdefault(item["page"], []).append(item)
    pages = check.progress.get("split_pages", {})
    decisions = check.progress["decisions"]
    # В прежних отчётах средняя часть ключа зависела от длины списка замечаний.
    # Сохраняем ключ уже принятого решения, в том числе для отмены через API.
    saved = {(parts[0], parts[2]): key for key in decisions if len(parts := key.split("-")) == 3}

    def split_key(page, point):
        return saved.get((page, point), f"{page}-0-{point}")

    for page, result in sorted(check.progress["results"].items(), key=lambda entry: int(entry[0])):
        covered = set()
        points = by_page.get(int(page), [])
        for index, finding in enumerate(result):
            key = page + "-" + str(index)
            row = {**finding, "key": key, "page": int(page), "decision": decisions.get(key)}
            if row["kind"] == "addition":
                # У дополнения до принятия нет собственного номера. Храним индекс
                # замечания, а фактический номер берём из текущего решения.
                later = row.pop("following", range(index + 1, len(result)))
                row["following_ids"] = []
                for ref in later:
                    if isinstance(ref, str):
                        row["following_ids"].append(ref)
                    elif item := decisions.get(f"{page}-{ref}", {}).get("item"):
                        row["following_ids"].append(item["id"])
            # В ранних отчётах страница могла содержать цитату без номера пункта.
            if row["kind"] == "page" and not row.get("id") and row.get("quote"):
                matches = [
                    item["id"] for item in points
                    if row["quote"] in item.get("comment", "")
                    and embedded_points(item["comment"])
                ]
                if len(matches) == 1:
                    row["id"] = matches[0]
            if row["kind"] == "page" and row.get("id") and row.get("reason") in {"boundary", "mismatch"}:
                point = next((p for p in points if p["id"] == row["id"]), None)
                if point and (plan := split_comment(point, pages.get(point["id"]))) and row["id"] not in covered:
                    if not row["decision"]:
                        key = split_key(page, row["id"])
                        row.update(key=key, decision=decisions.get(key))
                    covered.add(row["id"])
                    if not row["decision"] or row["decision"]["action"] != "reviewed":
                        row.update(kind="split", split=plan)
                        if plan["items"][-1]["page"] > int(page):
                            row["end_page"] = plan["items"][-1]["page"]
            yield row
        # Номера исходных замечаний не меняем. Обнаруживаем пропущенные
        # склейки и в старых сверках, где от модели не было сигнала.
        for item in points:
            if item["id"] in covered:
                continue
            key = split_key(page, item["id"])
            if check.published_id and key not in check.progress["decisions"]:
                continue
            if plan := split_comment(item, pages.get(item["id"])):
                yield {
                    "key": key, "kind": "split", "id": item["id"], "page": int(page), "split": plan,
                    "end_page": plan["items"][-1]["page"],
                    "decision": check.progress["decisions"].get(key),
                }


def findings(check):
    """Сохраняем исходные сигналы для просмотра, не выдавая их за решения эксперта."""
    notes = check.progress.get("observations", {})
    decisions = check.progress["decisions"]
    for row in _rows(check):
        if row["kind"] == "page" and not row["decision"] and (note := notes.get(row["key"])):
            links = note.get("related", [])
            if not any(decisions.get(key, {}).get("action") == "reject" for key in links):
                row["observation"] = note
        yield row


def awaiting_decision(row):
    return not row["decision"] and not row.get("observation")


def summary(check, actor):
    pending = [row for row in findings(check) if awaiting_decision(row)]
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
        "structure_incomplete": check.progress.get("structure_incomplete", False),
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


def refresh_addition_order(snapshot, layers, progress):
    """Повторно привязать предложения старого отчёта, не меняя решения и индексы."""
    results = dict(progress["results"])
    for key, rows in results.items():
        page = int(key)
        if 1 <= page <= len(layers):
            following = layers[page] if page < len(layers) else ""
            results[key] = addition_order(rows, snapshot, page, layers[page - 1], following)
    return {**progress, "results": results}


def link_continuations(snapshot, progress):
    """Если точная цитата пропуска вошла в предложенное дополнение, хватит одного решения."""
    notes = dict(progress.get("observations", {}))
    for page, rows in progress["results"].items():
        for i, row in enumerate(rows):
            key = f"{page}-{i}"
            quote = (row.get("quote") or "").strip()
            if (
                row["kind"] != "page" or row.get("reason") not in {"missing", "boundary"}
                or row.get("discarded") or row.get("review_suggestions") or len(quote) < 32 or key in notes
            ):
                continue
            matches = [
                (f"{p}-{j}", change["id"])
                for p, group in progress["results"].items() for j, change in enumerate(group)
                if change["kind"] == "edit" and change.get("field") == "comment"
                and (not row.get("id") or change["id"] == row["id"])
                and int(p) <= int(page) <= change.get("end_page", int(p))
                and change["after"].startswith(change["before"])
                and quote in change["after"][len(change["before"]):]
            ]
            if len(matches) == 1 and not any(quote in item.get("comment", "") for item in snapshot["items"]):
                related, point = matches[0]
                notes[key] = {"reason": "included", "related": [related], "point": point}
    return {**progress, "observations": notes} if notes else progress


def check_structure(snapshot, layers, progress, *, reviewed=()):
    """Дополнить разбор PDF с сохранением ключей и всех решений эксперта."""
    from .section_context import section_boundaries

    extra, spans = structure_findings(snapshot, layers)
    results = {page: list(rows) for page, rows in progress["results"].items()}
    continuations = dict(progress.get("continuations", {}))
    locations = dict(progress.get("split_pages", {}))
    for key, end in spans.items():
        continuations[key] = max(continuations.get(key, 0), end)
    points = {p["id"]: p for p in snapshot["items"]}
    for original in snapshot["items"]:
        page = original["page"]
        if page < len(layers) and embedded_points(original.get("comment", "")):
            locations.update(split_pages([original], page, layers[page - 1], layers[page]))
    additions = []
    for fix in reviewed:
        item = points[fix["id"]]
        field, value = fix["field"], fix["after"]
        if field == "end_page":
            continuations[item["id"]] = max(continuations.get(item["id"], 0), int(value))
            continue
        if field not in {"page", "comment", "continues", "section", "section_no"} or item.get(field) != fix["before"]:
            raise ValueError("Разметка изменилась после сверки")
        before = str(item.get(field) or "")
        after = str(value or "")
        if field == "comment" and not after.startswith(before):
            raise ValueError("Дополнение комментария не должно удалять исходный текст")
        additions.append((str(item["page"]), {
            "id": item["id"], "kind": "edit", "field": field, "before": before, "after": after,
            "start": 0, "end": len(before), "end_page": max(fix["source_pages"] + [item["page"]]),
            "source_page": min(fix["source_pages"] + [item["page"]]),
        }))
    additions.extend((page, row) for page, group in extra.items() for row in group)
    for page, row in additions:
        if page not in results:
            continue
        existing = results[page]
        if any(
            old.get("id") == row.get("id") and (
                old.get("field") == row.get("field")
                or row["kind"] == "page" and old.get("field") == "comment"
            )
            or row["kind"] == old["kind"] == "page" and old.get("reason") == row.get("reason")
            for old in existing
        ):
            continue
        existing.append({**row, "structure": True})
    updated = {**progress, "results": results, "split_pages": locations, "continuations": continuations}
    complete = [p for p in snapshot["items"] if p.get("section_no") and p.get("section")]
    if boundaries := section_boundaries(complete, layers[:10]):
        updated["section_boundaries"] = boundaries
    updated.pop("structure_incomplete", None)
    return link_continuations(snapshot, refresh_addition_order(snapshot, layers, updated))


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
            if evidence.get("visual"):
                progress["visual_pages"] = sorted({*progress.get("visual_pages", []), page})
            if evidence.get("continuations"):
                progress["continuations"] = {**progress.get("continuations", {}), **evidence["continuations"]}
            if evidence.get("split_pages"):
                progress["split_pages"] = {**progress.get("split_pages", {}), **evidence["split_pages"]}
        if len(progress["results"]) == check.pages:
            try:
                layers = read_layers(pdf, 1, check.pages)
                progress = check_structure(snapshot, layers, progress)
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


def finalize_publication(check, doc, published):
    """Не выдаём новую, вручную изменённую редакцию за целиком сверенную."""
    check.published_id = published
    if remaining(check):
        check.status = "partial"
    check.progress = {**check.progress, "changed": doc.model_dump(mode="json") != projected_document(check)}


def insert_point(items, item, row):
    later = set(row.get("following_ids", ()))
    position = next((
        i for i, current in enumerate(items)
        if current["page"] > item["page"]
        or current["page"] == item["page"] and current["id"] in later
    ), len(items))
    items.insert(position, item)


def projected_document(check):
    """Воспроизводим только принятые точечные правки по исходным позициям."""
    from copy import deepcopy

    doc = deepcopy(check.snapshot)
    items = {item["id"]: item for item in doc["items"]}
    edits = [row for row in findings(check) if row["decision"] and row["decision"]["action"] == "apply"]
    for row in edits:
        if row["kind"] == "addition":
            insert_point(doc["items"], row["decision"]["item"], row)
    for row in sorted((edit for edit in edits if edit["kind"] == "edit"), key=lambda x: -x["start"]):
        item = items[row["id"]]
        field = row["field"]
        value = item[field]
        if field in {"section_no", "uur", "udd", "page", "continues"}:
            item[field] = int(row["after"]) if field in {"udd", "page"} else row["after"] or None
            continue
        if field == "section" and not item.get("source_section") and check.edition_id:
            item["source_section"] = value
        item[field] = value[: row["start"]] + row["after"] + value[row["end"] :]
    for row in (r for r in edits if r["kind"] == "split"):
        item = items[row["id"]]
        plan = split_comment(item, check.progress.get("split_pages", {}).get(row["id"]))
        if not plan or len(plan["items"]) != len(row["decision"]["ids"]):
            raise ValueError("После правки границы пунктов изменились. Сначала отмените разделение.")
        if [(i["uur"], i["udd"]) for i in plan["items"]] != [
            (i["uur"], i["udd"]) for i in row["split"]["items"]
        ]:
            raise ValueError("Правка меняет уровни. Сначала отмените разделение и сверьте их.")
        item["comment"] = plan["remaining"]
        pos = doc["items"].index(item) + 1
        doc["items"][pos:pos] = [
            {**point, "id": key} for key, point in zip(row["decision"]["ids"], plan["items"], strict=True)
        ]
    return doc
