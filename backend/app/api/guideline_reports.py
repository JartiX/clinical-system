"""Сводка библиотеки и полное представление одной сверки для эксперта."""

from sqlalchemy import case, or_, select

from ..hypotheses.checks import (
    config,
    findings,
    outdated,
    passage_metadata,
    summary,
)
from ..hypotheses.missing_points import embedded_points
from ..hypotheses.review_plan import draft_findings, needs_working_copy
from ..models import GuidelineCheck, GuidelineDraft, GuidelineEdition
from .guideline_access import _draft


def _visible_checks(db, actor):
    # Без завершённых страниц ещё нет замечаний. В этом случае снимок не нужен.
    return db.execute(
        select(
            GuidelineCheck.id,
            GuidelineCheck.owner_id,
            GuidelineCheck.edition_id,
            GuidelineCheck.published_id,
            GuidelineCheck.draft_id,
            GuidelineCheck.status,
            GuidelineCheck.pages,
            GuidelineCheck.updated_at,
            GuidelineCheck.progress,
            case((GuidelineCheck.progress["results"] != {}, GuidelineCheck.snapshot)).label("snapshot"),
        )
        .where(
            or_(
                GuidelineCheck.edition_id.is_not(None),
                GuidelineCheck.published_id.is_not(None),
                GuidelineCheck.owner_id == actor,
            )
        )
        .order_by(GuidelineCheck.updated_at.desc())
    )


def check_summaries(db, rows):
    """Связанные рабочие копии нужны только для сверки ручных разделений владельца."""
    actor = db.info["account_id"]
    result = {}
    linked = {}
    for row in rows:
        issues = list(findings(row, include_evidence=False)) if row.progress["results"] else []
        if row.owner_id == actor and row.draft_id and needs_working_copy(issues):
            # Сохраняем место в порядке обновления, пока выбираем черновики одним запросом.
            result[row.id] = None
            linked[row.draft_id] = (row, issues)
        else:
            result[row.id] = summary(row, actor, rows=issues)
    if linked:
        working = dict(
            db.execute(
                select(GuidelineDraft.id, GuidelineDraft.payload["document"]["items"]).where(
                    GuidelineDraft.owner_id == actor, GuidelineDraft.id.in_(linked)
                )
            ).all()
        )
        for draft_id, (row, issues) in linked.items():
            annotated = draft_findings(row, working.get(draft_id), rows=issues, include_evidence=False)
            result[row.id] = summary(row, actor, rows=annotated)
    return list(result.values())


def library_checks(db):
    actor = db.info["account_id"]
    result = []
    for item in check_summaries(db, _visible_checks(db, actor)):
        result.append(item)
        if item["published_id"] and item["published_id"] != item["edition_id"]:
            result.append({**item, "edition_id": item["published_id"]})
    editions = db.scalars(select(GuidelineEdition.id).where(GuidelineEdition.original_pdf.is_not(None)))
    drafts = db.scalars(
        select(GuidelineDraft.id).where(
            GuidelineDraft.owner_id == actor, GuidelineDraft.original_pdf.is_not(None)
        )
    )
    return {**config(), "checks": result, "originals": [*editions, *drafts]}


def review_report(db, check):
    own = check.owner_id == db.info["account_id"]
    writable = own and not check.published_id and not outdated(db, check)
    draft = _draft(db, check.draft_id) if check.draft_id and own else None
    db.info["object_id"] = check.id
    may_read = own or bool(check.published_id)
    working = draft.payload["document"]["items"] if draft else None
    rows = draft_findings(check, working, include_evidence=may_read)
    info = summary(check, db.info["account_id"], rows=rows)
    snapshot = check.snapshot["items"] if may_read else []
    sections = dict.fromkeys((item["section_no"], item["section"]) for item in snapshot)
    boundaries, continuations = passage_metadata(check, snapshot, rows=rows) if may_read else ({}, {})
    draft_boundaries, draft_spans = {}, {}
    issues = rows if may_read else []
    if may_read:
        for finding in issues:
            candidate = finding.get("candidate")
            if candidate and candidate.get("section_no") and candidate.get("section"):
                sections[(candidate["section_no"], candidate["section"])] = None
    if working is not None:
        draft_boundaries, draft_spans = (
            (boundaries, continuations)
            if working == snapshot
            else passage_metadata(check, working, rows=rows)
        )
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
            item["id"]: parts
            for item in (working if working is not None else snapshot)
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
