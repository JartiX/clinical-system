"""Проверка оснований и история правок гипотез."""

from datetime import UTC, datetime
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select, text
from sqlalchemy.orm import Session, selectinload

from ..facts.repository import load_facts, lock_patient
from ..ingest.questionnaires import can_confirm
from ..models import (
    Fact,
    FactSource,
    Fragment,
    GuidelineEdition,
    GuidelinePublication,
    HypothesisRevision,
    IngestionRun,
    Patient,
)
from .editions import display_items


class Conflict(ValueError):
    """Данные карты изменились с момента редактирования."""


def guidelines(db: Session, q: str = "", include_archived: bool = False) -> list[dict]:
    publication = (
        select(GuidelinePublication.id)
        .where(GuidelinePublication.edition_id == GuidelineEdition.id)
        .order_by(GuidelinePublication.number.desc()).limit(1).scalar_subquery()
    )
    query = select(GuidelineEdition, publication).order_by(GuidelineEdition.is_current.desc(), GuidelineEdition.id)
    if not include_archived:
        query = query.where(GuidelineEdition.is_current)
    search = q.strip().casefold()
    result = []
    for edition, publication_id in db.execute(query):
        for item in display_items(edition):
            if not search or search in " ".join(map(str, item.values())).casefold():
                result.append({**item, "is_current": edition.is_current, "edition_id":edition.id,
                               "publication_id": str(publication_id) if publication_id else None})
    return result


def verified_facts(db: Session, patient: Patient) -> list[Fact]:
    questionnaires = db.scalars(
        select(Fact)
        .where(
            Fact.patient_id == patient.id,
            Fact.is_current,
            Fact.value.has_key("instrument"),
            Fact.confirmation_status == "confirmed",
        )
        .options(selectinload(Fact.sources).selectinload(FactSource.fragment).selectinload(Fragment.document))
    )
    return [
        fact
        for fact in [*load_facts(db, patient.id), *questionnaires]
        if fact.data_class == patient.data_class
        and fact.confirmation_status in {"confirmed", "corrected"}
        and fact.value.get("subject", "patient") == "patient"
        and not fact.value.get("review_reason")
        and fact.sources
        and all(
            src.fragment.document.is_current
            and src.fragment.document.patient_id == patient.id
            and src.fragment.document.data_class == patient.data_class
            for src in fact.sources
        )
    ]


def _sources(db, patient):
    return {
        str(fact.id): sorted(str(src.id) for src in fact.sources)
        for fact in verified_facts(db, patient)
        if "instrument" not in fact.value or can_confirm(fact.value, db)
    }


def _revisions(db, patient, hypothesis_id=None):
    query = select(HypothesisRevision).where(HypothesisRevision.patient_id == patient.id)
    if hypothesis_id is not None:
        query = query.where(HypothesisRevision.hypothesis_id == hypothesis_id)
    grouped = {}
    for row in db.scalars(query.order_by(HypothesisRevision.version)):
        grouped.setdefault(row.hypothesis_id, []).append(row)
    return grouped


def _view(rows, sources, current, labels):
    latest = rows[-1]
    stale = [key for key, ids in latest.source_ids.items() if sources.get(key) != ids]
    archived = [key for key in latest.decision["guideline_ids"] if key not in current]
    history = [
        dict(**row.decision, version=row.version, author=row.author, updated_at=row.updated_at) for row in rows
    ]
    return dict(
        **history[-1],
        id=str(latest.hypothesis_id),
        needs_review=bool(stale or archived),
        stale_fact_ids=stale,
        stale_facts=[labels[key] for key in stale if key in labels],
        stale_guideline_ids=archived,
        history=history,
    )


def board(db: Session, patient: Patient) -> list[dict]:
    groups = _revisions(db, patient)
    if not groups:
        return []
    sources = _sources(db, patient)
    current = {item["id"] for item in guidelines(db)}
    outdated = {
        UUID(key)
        for rows in groups.values()
        for key, ids in rows[-1].source_ids.items()
        if sources.get(key) != ids
    }
    labels = {}
    if outdated:
        query = select(Fact).where(
            Fact.patient_id == patient.id,
            Fact.data_class == patient.data_class,
            Fact.id.in_(outdated),
        )
        for fact in db.scalars(query):
            key = str(fact.id)
            labels[key] = {
                "id": key,
                "label": fact.value.get("label") or fact.value.get("instrument_name"),
                "date": fact.occurred_start.isoformat() if fact.occurred_start else None,
            }
    result = [_view(rows, sources, current, labels) for rows in groups.values()]
    return sorted(result, key=lambda h: h["updated_at"], reverse=True)


def same_decision(left: dict, right: dict) -> bool:
    """Порядок выбора доводов и пунктов не меняет решение."""
    return left.keys() == right.keys() and all(
        sorted(value) == sorted(right[key]) if key in {"pro", "contra", "guideline_ids"} else value == right[key]
        for key, value in left.items()
    )


def save(db: Session, patient: Patient, decision: dict, hypothesis_id: UUID | None = None) -> dict:
    lock_patient(db, patient.id)
    rows = []
    if hypothesis_id is not None:
        rows = _revisions(db, patient, hypothesis_id).get(hypothesis_id)
        if not rows:
            raise LookupError("Гипотеза не найдена")
        if decision.pop("version") != rows[-1].version:
            raise Conflict("Гипотеза изменена. Обновите карту перед сохранением")
        origin = rows[-1].decision["origin"]
        if decision.setdefault("origin", origin) != origin:
            raise ValueError("Нельзя менять источник гипотезы")
    else:
        request = db.info.get("hypothesis_request")
        # Один черновик может быть отправлен повторно после потери ответа.
        hypothesis_id = uuid5(patient.id, f"{db.info['actor']}/{request}") if request else uuid4()
        decision.setdefault("origin", "clinician")
        if request:
            existing = _revisions(db, patient, hypothesis_id).get(hypothesis_id)
            if existing:
                if not same_decision(existing[-1].decision, decision):
                    raise Conflict("Этот черновик уже сохранён. Откройте актуальную версию и сверьте изменения")
                rows = existing
    db.info["object_id"] = hypothesis_id
    ids = decision["pro"] + decision["contra"]
    sources = _sources(db, patient)
    if any(key not in sources for key in ids):
        raise Conflict("Выберите актуальные проверенные факты этой карты")
    if rows:
        previous = rows[-1]
        retained = set(ids).intersection(previous.decision["pro"] + previous.decision["contra"])
        if any(previous.source_ids.get(key) != sources[key] for key in retained):
            raise Conflict("Источники фактов изменились. Снимите устаревшие ссылки и проверьте основания")
    # Не допускаем смену редакции между проверкой ссылки и фиксацией решения.
    db.execute(text("LOCK TABLE guideline_edition IN SHARE MODE"))
    current = {item["id"] for item in guidelines(db)}
    if not current.issuperset(decision["guideline_ids"]):
        raise Conflict("Выберите пункты действующей редакции КР")
    if rows and same_decision(rows[-1].decision, decision):
        return _view(rows, sources, current, {})
    now = datetime.now(UTC)
    row = HypothesisRevision(
        hypothesis_id=hypothesis_id,
        version=len(rows) + 1,
        patient_id=patient.id,
        author=db.info["actor"],
        updated_at=now,
        decision=decision,
        source_ids={key: sources[key] for key in ids},
    )
    db.add(row)
    db.add(
        IngestionRun(
            patient_id=patient.id,
            kind="hypothesis",
            agent=row.author,
            status="done",
            started_at=now,
            finished_at=now,
            report={
                "hypothesis_id": str(hypothesis_id),
                "version": row.version,
                "status": decision["status"],
                "origin": decision["origin"],
            },
        )
    )
    db.flush()
    return _view([*rows, row], sources, current, {})
