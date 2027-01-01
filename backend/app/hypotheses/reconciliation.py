"""Объединение результатов постраничной сверки с локальными проверками документа."""

from . import paragraphs
from .comparison import addition_order, split_pages
from .passage_sources import long_comments
from .point_splitting import embedded_points
from .recognition import corrected_issue
from .section_context import section_boundaries
from .structure import structure_findings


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
            if row.get("parser") and row.get("reason") == "source" and key not in notes:
                fixed = corrected_issue(quote, rows, snapshot["items"])
                if fixed:
                    point, indices = fixed
                    notes[key] = {
                        "reason": "included",
                        "related": [f"{page}-{j}" for j in indices],
                        "point": point,
                    }
            if (
                row["kind"] != "page"
                or row.get("reason") not in {"missing", "boundary"}
                or row.get("discarded")
                or row.get("review_suggestions")
                or len(quote) < 32
                or key in notes
            ):
                continue
            matches = [
                (f"{p}-{j}", change["id"])
                for p, group in progress["results"].items()
                for j, change in enumerate(group)
                if change["kind"] == "edit"
                and change.get("field") == "comment"
                and (not row.get("id") or change["id"] == row["id"])
                and int(p) <= int(page) <= change.get("end_page", int(p))
                and change["after"].startswith(change["before"])
                and quote in change["after"][len(change["before"]) :]
            ]
            if len(matches) == 1 and not any(quote in item.get("comment", "") for item in snapshot["items"]):
                related, point = matches[0]
                notes[key] = {"reason": "included", "related": [related], "point": point}
    return {**progress, "observations": notes} if notes else progress


def _reviewed_edits(points, reviewed, continuations):
    """Сначала сверяем исходные значения и запрет удаления текста в дополнении."""
    additions = []
    for fix in reviewed:
        item = points[fix["id"]]
        field, value = fix["field"], fix["after"]
        if field == "end_page":
            continuations[item["id"]] = max(continuations.get(item["id"], 0), int(value))
            continue
        if (
            field not in {"page", "comment", "continues", "section", "section_no"}
            or item.get(field) != fix["before"]
        ):
            raise ValueError("Разметка изменилась после сверки")
        before = str(item.get(field) or "")
        after = str(value or "")
        if field == "comment" and not after.startswith(before):
            raise ValueError("Дополнение комментария не должно удалять исходный текст")
        additions.append(
            (
                str(item["page"]),
                {
                    "id": item["id"],
                    "kind": "edit",
                    "field": field,
                    "before": before,
                    "after": after,
                    "start": 0,
                    "end": len(before),
                    "end_page": max(fix["source_pages"] + [item["page"]]),
                    "source_page": min(fix["source_pages"] + [item["page"]]),
                },
            )
        )
    return additions


def _covers(old, row):
    """На одном листе у разных пунктов может быть одинаковая причина сверки."""
    if old.get("id") != row.get("id"):
        return False
    if row["kind"] == "page":
        if old["kind"] == "page":
            return old.get("reason") == row.get("reason")
        return old.get("field") == "comment" and old["after"].startswith(old["before"])
    return old.get("field") == row.get("field")


def check_structure(snapshot, layers, progress, *, reviewed=(), pdf=None):
    """Дополнить разбор PDF с сохранением ключей и всех решений эксперта."""
    starts = paragraphs.transitions(pdf)
    extra, spans = structure_findings(snapshot, layers, transitions=starts)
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
    additions = _reviewed_edits(points, reviewed, continuations)
    additions.extend((page, row) for page, group in extra.items() for row in group)
    for page, row in additions:
        if page not in results:
            continue
        existing = results[page]
        if any(_covers(old, row) for old in existing):
            continue
        existing.append({**row, "structure": True})
    updated = {**progress, "results": results, "split_pages": locations, "continuations": continuations}
    complete = [p for p in snapshot["items"] if p.get("section_no") and p.get("section")]
    boundaries = section_boundaries(complete, layers[:10], starts=starts)
    if boundaries:
        updated["section_boundaries"] = boundaries
    notes = dict(progress.get("observations", {}))
    for page, group in results.items():
        number = int(page)
        distant = long_comments(points.values(), number, layers[number - 1 : number + 3]) if group else {}
        for index, row in enumerate(group):
            quote = (row.get("quote") or "").strip()
            if (
                row["kind"] == "page"
                and len(quote) >= 32
                and distant
                and not (row.get("discarded") or row.get("review_suggestions") or row.get("parser"))
                and row.get("reason") in {"missing", "boundary", "mismatch", "unreadable"}
            ):
                matches = [
                    key
                    for key in distant
                    if points[key]["comment"].count(quote) == 1
                    and row.get("id") in {None, key}
                    and not embedded_points(points[key]["comment"])
                ]
                if len(matches) == 1:
                    point = matches[0]
                    group[index] = {**row, "id": point, "end_page": distant[point].end_page}
                    if row["reason"] != "unreadable":
                        notes.setdefault(
                            f"{page}-{index}", {"reason": "covered", "point": point, "related": []}
                        )
            if row["kind"] != "page" or not row.get("structure") or row.get("reason") != "boundary":
                continue
            key = row.get("id")
            boundary = boundaries.get(key)
            if boundary or row.get("outside"):
                heading = boundary and boundary.get("kind") != "context"
                notes.setdefault(
                    f"{page}-{index}",
                    {
                        "reason": "heading" if heading else "outside",
                        "point": key,
                        "related": [],
                    },
                )
    if notes:
        updated["observations"] = notes
    updated.pop("structure_incomplete", None)
    return link_continuations(snapshot, refresh_addition_order(snapshot, layers, updated))
