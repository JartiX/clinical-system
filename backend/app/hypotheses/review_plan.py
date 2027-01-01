"""Представление замечаний и воспроизведение решений эксперта без записи в базу."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256

from .grade_review import attach_split_evidence
from .manual_splits import annotate_splits
from .point_splitting import (
    _EMPTY_GRADE,
    _GRADE_LETTERS,
    embedded_points,
    split_comment,
)
from .section_context import passage_boundaries


def remaining(check):
    return [n for n in range(1, check.pages + 1) if str(n) not in check.progress["results"]]


def passage_metadata(check, items, *, rows=None):
    """Границы для конкретной версии текста, включая новые и выделенные пункты."""
    boundaries = passage_boundaries(items, getattr(check, "pdf", None))
    spans = dict(check.progress.get("continuations", {}))
    present = {row.get("item_id") or row["id"]: row for row in items}
    for row in (rows if rows is not None else findings(check, include_evidence=False)):
        decision = row["decision"]
        if not decision or decision["action"] != "apply":
            continue
        if row["kind"] == "addition" and row.get("end_page"):
            item = decision["item"]
            if item["id"] in present:
                spans[item["id"]] = row["end_page"]
        elif row["kind"] == "split" and any(key in present for key in decision["ids"]):
            # Конец исходного составного блока больше не принадлежит родителю.
            if row["split"]["items"][-1]["page"] > row["page"]:
                spans.pop(row["id"], None)
    for key, boundary in boundaries.items():
        if boundary.get("page"):
            spans[key] = max(spans.get(key, 0), boundary["page"])
    return boundaries, {
        k: end for k, end in spans.items()
        if k in present and present[k]["page"] < end <= check.snapshot["pages"]
    }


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
                    item["id"]
                    for item in points
                    if row["quote"] in item.get("comment", "") and embedded_points(item["comment"])
                ]
                if len(matches) == 1:
                    row["id"] = matches[0]
            if row["kind"] == "page" and row.get("id") and row.get("reason") in {"boundary", "mismatch"}:
                point = next((p for p in points if p["id"] == row["id"]), None)
                if (
                    point
                    and (plan := split_comment(point, pages.get(point["id"])))
                    and row["id"] not in covered
                ):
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
                    "key": key,
                    "kind": "split",
                    "id": item["id"],
                    "page": int(page),
                    "split": plan,
                    "end_page": plan["items"][-1]["page"],
                    "decision": check.progress["decisions"].get(key),
                }


def _source_digest(check):
    if not check.progress.get("split_evidence"):
        return None
    source = getattr(check, "pdf", None)
    return sha256(source).hexdigest() if source else None


def findings(check, *, include_evidence=True):
    """Сохраняем исходные сигналы для просмотра, не выдавая их за решения эксперта."""
    notes = check.progress.get("observations", {})
    decisions = check.progress["decisions"]
    originals = {item["id"]: item for item in check.snapshot["items"]}
    digest = _source_digest(check) if include_evidence else None
    for row in _rows(check):
        if row["kind"] == "split":
            attach_split_evidence(row, check.progress, digest)
        grade = row.get("visual_grade") or {}
        if row["kind"] == "page" and not row["decision"] and grade.get("state") == "empty":
            # Это сверка исходного пустого поля, а не исправление и не решение от лица эксперта.
            point = originals.get(row.get("id"))
            signature = _EMPTY_GRADE.fullmatch(grade.get("quote") or "")
            if (
                point and point.get("udd") == "not_stated" and point["page"] == row["page"]
                and signature and ")" in signature[0]
                and signature[1].upper().translate(_GRADE_LETTERS) == (point.get("uur") or "").translate(_GRADE_LETTERS)
                and not (row.get("discarded") or row.get("review_suggestions"))
            ):
                row["observation"] = {"reason": "source", "point": point["id"], "related": []}
        if row["kind"] == "page" and not row["decision"] and (note := notes.get(row["key"])):
            links = note.get("related", [])
            if not any(decisions.get(key, {}).get("action") == "reject" for key in links):
                row["observation"] = note
        yield row


def awaiting_decision(row):
    return not row["decision"] and not row.get("observation")


def needs_working_copy(rows):
    return any(row["kind"] == "split" and (row["decision"] or {}).get("action") != "apply" for row in rows)


def draft_findings(check, working=None, *, rows=None, include_evidence=True):
    """Сначала определяем текущие границы, затем сверяем отпечатки с подлинником."""
    if rows is None:
        rows = list(findings(check, include_evidence=False))
    if working is not None and needs_working_copy(rows):
        baseline = check.snapshot["items"]
        if any((row["decision"] or {}).get("action") == "apply" for row in rows):
            baseline = projected_document(check, rows=rows)["items"]
        annotate_splits(check, rows, working, baseline)
    if include_evidence and check.progress.get("split_evidence"):
        digest = _source_digest(check)
        for row in rows:
            if row["kind"] == "split":
                attach_split_evidence(row, check.progress, digest)
    return rows


def summary(check, actor, *, rows=None):
    if rows is None:
        rows = findings(check, include_evidence=False) if check.progress["results"] else ()
    pending = [row for row in rows if awaiting_decision(row)]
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


def finalize_publication(check, doc, published):
    """Не выдаём новую, вручную изменённую редакцию за целиком сверенную."""
    check.published_id = published
    if remaining(check):
        check.status = "partial"
    check.progress = {**check.progress, "changed": doc.model_dump(mode="json") != projected_document(check)}


def insert_point(items, item, row):
    later = set(row.get("following_ids", ()))
    position = next(
        (
            i
            for i, current in enumerate(items)
            if current["page"] > item["page"] or current["page"] == item["page"] and current["id"] in later
        ),
        len(items),
    )
    items.insert(position, item)


def projected_document(check, *, rows=None):
    """Воспроизводим только принятые точечные правки по исходным позициям."""
    doc = deepcopy(check.snapshot)
    items = {item["id"]: item for item in doc["items"]}
    if rows is None:
        rows = findings(check, include_evidence=False)
    edits = [row for row in rows if row["decision"] and row["decision"]["action"] == "apply"]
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
