"""Применение и отмена решения с сохранением ручных правок и принадлежности текста."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from ..auth.access import Database
from ..hypotheses.checks import (
    insert_point,
    projected_document,
)
from ..hypotheses.editions import basis
from ..hypotheses.import_guidelines import Guideline, Item
from ..hypotheses.manual_splits import apply_moved_edit
from ..hypotheses.review_plan import draft_findings
from ..models import GuidelineCheck
from .guideline_access import _draft
from .guideline_drafts import store_draft
from .guideline_requests import Decision, Draft


def _new_draft(db, check):
    doc = Guideline.model_validate(check.snapshot)
    return Draft(
        kind="edit",
        document=doc,
        original=doc.model_copy(deep=True),
        source_edition=check.edition_id,
        **basis(db, doc.id),
    )


def free_point_ids(values: Draft, snapshot: dict, decisions: dict, count: int) -> list[str]:
    """Резервируем также удалённые номера основания и ещё действующих решений."""
    limit = 9_999_999_999
    if count < 1 or len(values.document.items) + count > 10_000:
        raise HTTPException(422, "Нет свободных номеров для новых пунктов.")
    used = {int(i.id[1:]) for doc in (values.document, values.original) for i in doc.items}
    used.update(int(i["id"][1:]) for i in snapshot["items"])
    for decision in decisions.values():
        used.update(int(key[1:]) for key in decision.get("ids", ()))
        if item := decision.get("item"):
            used.add(int(item["id"][1:]))
    candidate = max(used, default=0) + 1
    result = []
    for _ in range(count):
        if candidate > limit:
            candidate = 1
        while candidate in used:
            candidate += 1
        result.append(f"K{candidate:03d}")
        used.add(candidate)
        candidate += 1
    return result


def record_decision(db: Database, check: GuidelineCheck, body: Decision):
    revision = (
        datetime.fromisoformat(check.progress["last_decision"])
        if "last_decision" in check.progress
        else check.updated_at
    )
    if body.updated_at != revision:
        raise HTTPException(409, "Очередь обновилась. Проверьте текущее замечание.")
    if body.action == "reviewed" and bool(body.draft_version) != bool(check.draft_id):
        raise HTTPException(409, "Черновик изменился. Откройте актуальную разметку.")
    reverting = (
        body.action == "undo" and check.progress["decisions"].get(body.key, {}).get("action") == "apply"
    )
    version = body.draft_version if body.action in {"reviewed", "apply"} or reverting else None
    draft = _draft(db, check.draft_id, version) if check.draft_id else None
    working = draft.payload["document"]["items"] if draft else None
    issues = draft_findings(check, working, include_evidence=False)
    row = next((f for f in issues if f["key"] == body.key), None)
    if not row or row.get("observation") or bool(row["decision"]) != (body.action == "undo"):
        raise HTTPException(409, "Замечание уже разобрано или недоступно.")
    if body.action != "undo" and (row["kind"] in {"edit", "addition", "split"}) != (
        body.action in {"apply", "reject"}
    ):
        raise HTTPException(422, "Проверьте действие.")
    if (body.details is not None) != (row["kind"] == "addition" and body.action == "apply"):
        raise HTTPException(422, "Сверьте раздел и уровни нового пункта с оригиналом.")
    decisions = dict(check.progress["decisions"])
    edit = body.action == "apply" or reverting
    before = projected_document(check, rows=issues) if edit and row["kind"] != "addition" else None
    if body.action == "undo":
        del decisions[body.key]
    else:
        decisions[body.key] = {"action": body.action, "actor": db.info["actor"]}
    if edit:
        if bool(body.draft_version) != bool(check.draft_id):
            raise HTTPException(409, "Откройте актуальный черновик и повторите сверку.")
        if draft:
            values = Draft.model_validate({**draft.payload, "id": draft.id, "version": draft.version})
        else:
            values = _new_draft(db, check)
        if row["kind"] == "addition":
            key = _change_points(values, row, body, decisions, check.snapshot)
            touched = {key}
        else:
            if row["kind"] == "split" and body.action == "apply":
                decisions[body.key]["ids"] = free_point_ids(
                    values, check.snapshot, decisions, len(row["split"]["items"])
                )
            check.progress = {**check.progress, "decisions": decisions}
            try:
                after = projected_document(check)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            try:
                pages = check.progress.get("split_pages", {}).get(row["id"])
                touched = apply_moved_edit(values.document, before, after, row, pages)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            if touched is None:
                touched = _apply_projection(values.document, before, after, row)
        values.reviewed_ids = [i for i in values.reviewed_ids if i not in touched]
        check.draft_id = store_draft(db, values).id
    # Решения не продлевают срок обработки страницы и не конфликтуют с фоновым прогрессом.
    changed = max(datetime.now(UTC), revision + timedelta(microseconds=1))
    if not check.progress.get("inflight"):
        check.updated_at = changed
    check.progress = {**check.progress, "decisions": decisions, "last_decision": changed.isoformat()}
    db.info["object_id"] = check.id
    db.flush()


def _apply_projection(doc, before, after, row):
    """Переносим только изменившиеся поля. Не затираем правки эксперта и не теряем продолжения."""
    old = {item["id"]: item for item in before["items"]}
    new = {item["id"]: item for item in after["items"]}
    current = {item.id: item for item in doc.items}
    conflict = "Текст или страница уже изменены вручную. Сверьте их в редакторе."
    touched = set()
    if row["id"] not in current or current[row["id"]].page != old[row["id"]]["page"]:
        raise HTTPException(409, conflict)
    if row["kind"] == "split" and any(
        getattr(current[row["id"]], field) != old[row["id"]][field]
        for field in ("section", "section_no", "comment")
    ):
        raise HTTPException(409, conflict)
    for key in old.keys() - new.keys():
        if (
            key not in current
            or current[key].model_dump(mode="json") != old[key]
            or any(i.continues == key for i in doc.items)
        ):
            raise HTTPException(
                409, "Выделенный пункт уже исправлен или связан с продолжением. Сверьте черновик."
            )
        doc.items.remove(current[key])
        touched.add(key)
    for key in old.keys() & new.keys():
        for name, value in new[key].items():
            if value == old[key].get(name):
                continue
            if key not in current or getattr(current[key], name) != old[key].get(name):
                raise HTTPException(409, conflict)
            setattr(current[key], name, value)
            touched.add(key)
    position = doc.items.index(current[row["id"]]) + 1
    for key, item in new.items():
        if key in old:
            continue
        if key in current or any(
            i.section_no == item["section_no"] and " ".join(i.text.split()) == " ".join(item["text"].split())
            for i in doc.items
        ):
            raise HTTPException(409, "Этот пункт уже есть в разделе. Проверьте черновик.")
        doc.items.insert(position, Item.model_validate(item))
        touched.add(key)
        position += 1
    if not touched and row["kind"] == "edit" and row["field"] != "comment":
        raise HTTPException(409, conflict)
    return touched


def _change_points(values, row, body, decisions, snapshot):
    doc = values.document
    points = doc.model_dump(mode="json")["items"]
    if body.action == "undo":
        saved = row["decision"]["item"]
        if saved not in points or any(i["continues"] == saved["id"] for i in points):
            raise HTTPException(409, "Пункт изменён или связан с продолжением. Сверьте его в редакторе.")
        points.remove(saved)
        key = saved["id"]
    else:
        candidate = row["candidate"]
        if any(
            i["section_no"] == body.details.section_no
            and " ".join(i["text"].split()) == " ".join(candidate["text"].split())
            for i in points
        ):
            raise HTTPException(409, "Этот текст уже есть в черновике.")
        key = free_point_ids(values, snapshot, decisions, 1)[0]
        item = Item(
            id=key,
            page=row["page"],
            text=candidate["text"],
            comment=candidate["comment"],
            **body.details.model_dump(),
        ).model_dump(mode="json")
        insert_point(points, item, row)
        decisions[body.key]["item"] = item
    doc.items = [Item.model_validate(point) for point in points]
    return key
