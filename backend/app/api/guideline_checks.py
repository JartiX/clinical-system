"""Вычитка всего документа. Только эксперт инициирует сверку и принимает правки."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from sqlalchemy import or_, select, text

from ..assistant.plans import digest
from ..auth.access import Database
from ..hypotheses.checks import (
    ACTIVE,
    LEASE,
    config,
    findings,
    insert_point,
    outdated,
    passage_metadata,
    projected_document,
    summary,
)
from ..hypotheses.editions import basis, document
from ..hypotheses.import_guidelines import MAX_BYTES, EvidenceLevel, Guideline, Item
from ..hypotheses.missing_points import embedded_points, split_comment
from ..hypotheses.printed_pages import check_pdf, render_page
from ..models import GuidelineCheck, GuidelineDraft, GuidelineEdition
from .guidelines import Draft, _draft, _edition, _expert, _lock_check_links, save_draft

router = APIRouter(prefix="/api/guidelines/checks", tags=["Сверка рекомендаций"])


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edition_id: str | None = Field(default=None, min_length=1, max_length=32)
    draft_id: UUID | None = None
    draft_version: int | None = Field(default=None, strict=True, ge=1)
    route_revision: str = Field(max_length=64)
    confirmed: StrictBool


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["pause", "resume"]
    route_revision: str | None = None
    confirmed: StrictBool = False


class Details(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    section: str = Field(min_length=1, max_length=1024)
    section_no: str = Field(min_length=1, max_length=48)
    uur: Literal["A", "B", "C", "А", "В", "С"]
    udd: EvidenceLevel


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[0-9]{1,4}-[0-9]{1,5}(?:-K[0-9]{1,10})?$")
    action: Literal["apply", "reject", "reviewed", "undo"]
    draft_version: int | None = Field(default=None, strict=True, ge=1)
    updated_at: datetime
    details: Details | None = None


def _check(db, key, *, write=False):
    _expert(db)
    if write:
        db.execute(text("LOCK TABLE guideline_edition IN SHARE MODE"))
    check = db.get(GuidelineCheck, key, with_for_update=write)
    if not check or (
        not check.edition_id and not check.published_id and check.owner_id != db.info["account_id"]
    ):
        raise HTTPException(404, "Сверка недоступна.")
    db.info["object_id"] = check.id
    if write and (check.published_id or check.owner_id != db.info["account_id"]):
        raise HTTPException(409, "Сверка закрыта или принадлежит другому эксперту.")
    if write and outdated(db, check):
        raise HTTPException(409, "Редакция больше не действует. Откройте актуальную публикацию.")
    return check


def _confirm(body):
    route = config()
    if not body.confirmed or not route["revision"] or route["revision"] != body.route_revision:
        raise HTTPException(409, "Проверьте доступность и маршрут модели, затем подтвердите отправку заново.")
    return route["revision"]


@router.get("")
def checks(db: Database):
    _expert(db)
    actor = db.info["account_id"]
    rows = db.scalars(
        select(GuidelineCheck)
        .where(
            or_(
                GuidelineCheck.edition_id.is_not(None),
                GuidelineCheck.published_id.is_not(None),
                GuidelineCheck.owner_id == actor,
            )
        )
        .order_by(GuidelineCheck.updated_at.desc())
    )
    result = []
    for row in rows:
        item = summary(row, actor)
        result.append(item)
        if row.published_id and row.published_id != row.edition_id:
            result.append({**item, "edition_id": row.published_id})
    editions = db.scalars(select(GuidelineEdition.id).where(GuidelineEdition.original_pdf.is_not(None)))
    drafts = db.scalars(
        select(GuidelineDraft.id).where(
            GuidelineDraft.owner_id == actor, GuidelineDraft.original_pdf.is_not(None)
        )
    )
    return {**config(), "checks": result, "originals": [*editions, *drafts]}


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
                "results": {}, "decisions": {}, "failures": {}, "scans": True,
                "pdf_issues": [] if body.edition_id else draft.payload.get("pdf_issues", []),
            },
        )
        db.add(row)
        db.flush()
        row.progress = {**row.progress, "last_decision": row.updated_at.isoformat()}
    db.info["object_id"] = row.id
    return summary(row, db.info["account_id"])


@router.get("/{check_id}")
def report(check_id: UUID, db: Database):
    check = _check(db, check_id)
    info = summary(check, db.info["account_id"])
    writable = info["owned"] and not check.published_id and not outdated(db, check)
    draft = db.get(GuidelineDraft, info["draft_id"]) if info["draft_id"] else None
    may_read = info["owned"] or bool(check.published_id)
    working = draft.payload["document"]["items"] if draft and info["owned"] else None
    snapshot = check.snapshot["items"] if may_read else []
    sections = dict.fromkeys((item["section_no"], item["section"]) for item in snapshot)
    boundaries, continuations = passage_metadata(check, snapshot) if may_read else ({}, {})
    draft_boundaries, draft_spans = {}, {}
    issues = list(findings(check)) if may_read else []
    if may_read:
        for finding in issues:
            candidate = finding.get("candidate")
            if candidate and candidate.get("section_no") and candidate.get("section"):
                sections[(candidate["section_no"], candidate["section"])] = None
    if working is not None:
        draft_boundaries, draft_spans = passage_metadata(check, working)
        by_id = {x["id"]: x for x in working}
        for issue in issues:
            if issue["kind"] == "split" and not issue["decision"]:
                current = by_id.get(issue["id"])
                pages = check.progress.get("split_pages", {}).get(issue["id"])
                if current and (plan := split_comment(current, pages)):
                    issue["split"] = plan
                else:
                    issue["modified"] = True
    return {
        **info,
        "title": check.snapshot["title"],
        "version": check.snapshot["version"],
        "sections": [{"section_no": number, "section": title} for number, title in sections],
        "findings": issues,
        "section_boundaries": boundaries,
        "draft_section_boundaries": draft_boundaries,
        "draft_continuations": draft_spans,
        "draft_passages": working,
        "embedded": {
            item["id"]: parts for item in (working if working is not None else snapshot)
            if (parts := embedded_points(item.get("comment") or ""))
        },
        "passages": [
            {**item, **({"end_page": continuations[item["id"]]} if item["id"] in continuations else {})}
            for item in snapshot
        ],
        "visual_pages": check.progress.get("visual_pages", []) if may_read else [],
        "draft_version": draft.version if draft else None,
        "readonly": not writable,
    }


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
            "results": check.progress["results"],
            "decisions": check.progress["decisions"],
            "failures": {},
            "scans": True,
            "visual_pages": check.progress.get("visual_pages", []),
            "continuations": check.progress.get("continuations", {}),
            "split_pages": check.progress.get("split_pages", {}),
            "observations": check.progress.get("observations", {}),
            "pdf_issues": check.progress.get("pdf_issues", []),
            "last_decision": check.progress.get("last_decision", check.updated_at.isoformat()),
        }
        check.status = "queued"
        check.updated_at = datetime.now(UTC)
    return summary(check, db.info["account_id"])


def _new_draft(db, check):
    doc = Guideline.model_validate(check.snapshot)
    return Draft(
        kind="edit",
        document=doc,
        original=doc.model_copy(deep=True),
        source_edition=check.edition_id,
        **basis(db, doc.id),
    )


@router.post("/{check_id}/draft")
def linked_draft(check_id: UUID, db: Database):
    check = _check(db, check_id, write=True)
    if not check.draft_id:
        saved = save_draft(_new_draft(db, check), db)
        check.draft_id = saved["id"]
    db.info["object_id"] = check.id
    return {"id": check.draft_id}


@router.post("/{check_id}/decision")
def decide(check_id: UUID, body: Decision, db: Database):
    check = _check(db, check_id, write=True)
    revision = (
        datetime.fromisoformat(check.progress["last_decision"])
        if "last_decision" in check.progress
        else check.updated_at
    )
    if body.updated_at != revision:
        raise HTTPException(409, "Очередь обновилась. Проверьте текущее замечание.")
    if body.action == "reviewed":
        if bool(body.draft_version) != bool(check.draft_id):
            raise HTTPException(409, "Черновик изменился. Откройте актуальную разметку.")
        if check.draft_id:
            _draft(db, check.draft_id, body.draft_version)
    row = next((f for f in findings(check) if f["key"] == body.key), None)
    if not row or row.get("observation") or bool(row["decision"]) != (body.action == "undo"):
        raise HTTPException(409, "Замечание уже разобрано или недоступно.")
    if body.action != "undo" and (row["kind"] in {"edit", "addition", "split"}) != (
        body.action in {"apply", "reject"}
    ):
        raise HTTPException(422, "Проверьте действие.")
    if (body.details is not None) != (row["kind"] == "addition" and body.action == "apply"):
        raise HTTPException(422, "Сверьте раздел и уровни нового пункта с оригиналом.")
    decisions = dict(check.progress["decisions"])
    edit = body.action == "apply" or (body.action == "undo" and row["decision"]["action"] == "apply")
    before = projected_document(check) if edit else None
    if body.action == "undo":
        del decisions[body.key]
    else:
        decisions[body.key] = {"action": body.action, "actor": db.info["actor"]}
    check.progress = {**check.progress, "decisions": decisions}
    if edit:
        if bool(body.draft_version) != bool(check.draft_id):
            raise HTTPException(409, "Откройте актуальный черновик и повторите сверку.")
        if check.draft_id:
            draft = _draft(db, check.draft_id, body.draft_version)
            values = Draft.model_validate({**draft.payload, "id": draft.id, "version": draft.version})
        else:
            values = _new_draft(db, check)
        if row["kind"] == "addition":
            key = _change_points(values.document, row, body, decisions, check.snapshot)
            check.progress = {**check.progress, "decisions": decisions}
            touched = {key}
        else:
            if row["kind"] == "split" and body.action == "apply":
                used = [int(i.id[1:]) for i in values.document.items]
                used.extend(int(i["id"][1:]) for i in check.snapshot["items"])
                count = len(row["split"]["items"])
                if max(used) + count > 9999999999 or len(values.document.items) + count > 10000:
                    raise HTTPException(422, "Нет свободных номеров для новых пунктов.")
                decisions[body.key]["ids"] = [f"K{max(used) + i + 1:03}" for i in range(count)]
                check.progress = {**check.progress, "decisions": decisions}
            try:
                after = projected_document(check)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            touched = _apply_projection(values.document, before, after, row)
        values.reviewed_ids = [i for i in values.reviewed_ids if i not in touched]
        saved = save_draft(values, db)
        check.draft_id = saved["id"]
    # Решения не продлевают срок обработки страницы и не конфликтуют с фоновым прогрессом.
    changed = max(datetime.now(UTC), revision + timedelta(microseconds=1))
    if not check.progress.get("inflight"):
        check.updated_at = changed
    check.progress = {**check.progress, "last_decision": changed.isoformat()}
    db.info["object_id"] = check.id
    db.flush()
    return report(check_id, db)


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
        if key not in current or current[key].model_dump(mode="json") != old[key] or any(
            i.continues == key for i in doc.items
        ):
            raise HTTPException(409, "Выделенный пункт уже исправлен или связан с продолжением. Сверьте черновик.")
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


def _change_points(doc, row, body, decisions, snapshot):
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
            and " ".join(i["text"].split()) == " ".join(candidate["text"].split()) for i in points
        ):
            raise HTTPException(409, "Этот текст уже есть в черновике.")
        # Удалённый вручную номер ещё может использоваться в замечаниях к оригиналу.
        number = max(int(i["id"][1:]) for i in points + snapshot["items"]) + 1
        if number > 9999999999 or len(points) >= 10000:
            raise HTTPException(422, "Нет свободного номера пункта.")
        key = f"K{number:03}"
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
