"""Проверка выбранных версий и перенос предложений по одной карте."""

from collections.abc import Iterator
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from ..extraction.catalog import active_catalog
from ..extraction.pipeline import refresh
from ..models import Fact, IngestionRun, Patient
from .overview import overview
from .repository import (
    StaleFact,
    check_transition,
    load_facts,
    lock_patient,
    review_fact,
)
from .schema import Review, corrected_value


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    version: int = Field(strict=True, ge=1)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[Reference] = Field(min_length=1, max_length=20)


class Proposal(Reference):
    status: Literal["confirmed", "corrected", "rejected"]
    changes: dict = Field(default_factory=dict)


class Export(BaseModel):
    model_config = ConfigDict(extra="forbid")
    drafts: list[Proposal] = Field(default_factory=list, max_length=5000)
    include_saved: bool = Field(default=True, strict=True)


class Transfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["clinical.fact-decisions.v1"]
    patient_id: UUID
    decisions: list[Proposal] = Field(min_length=1, max_length=5000)


def eligible(view: dict) -> set[str]:
    conflicts = {key for conflict in view["conflicts"] for key in conflict["fact_ids"]}
    return {
        item["id"]
        for item in view["facts"]
        if item["status"] == "unconfirmed"
        and item["source_method"] == "rules"
        and item.get("intent") != "mention"
        and not (item["fact_type"] == "event" and item.get("intent") != "actual")
        and item.get("subject", "patient") == "patient"
        and item["id"] not in conflicts
        and not item.get("comparisons")
        and item.get("reference_status") not in {"above", "below"}
        and not (item.get("reference_text") and item.get("reference_status")=="unknown")
        and not item.get("unit_inferred")
        and not (item["fact_type"] == "measurement" and not item.get("unit"))
        and not any(
            item.get(flag)
            for flag in (
                "negated",
                "uncertain",
                "review_reason",
                "review_advice",
                "model_suggestion",
                "missing",
                "derived",
                "date_approximate",
                "reviewer",
            )
        )
        and item["sources"]
        and all(src["quote"].strip() for src in item["sources"])
    }


def accept(db: Session, patient: Patient, selection: Selection) -> int:
    lock_patient(db, patient.id)
    view = overview(db, patient)
    allowed = eligible(view)
    current = {item["id"]: item["version"] for item in view["facts"]}
    if view["queued"]:
        raise StaleFact("Дождитесь окончания обработки документов")
    if len({ref.id for ref in selection.facts}) != len(selection.facts):
        raise ValueError("Повторяющийся факт")
    if any(str(ref.id) not in allowed or current[str(ref.id)] != ref.version for ref in selection.facts):
        raise StaleFact("Состав группы изменился или нужен отдельный просмотр. Обновите список")
    decision = Review(status="confirmed", reviewer=db.info["actor"])
    results = [review_fact(db, ref.id, decision) for ref in selection.facts]
    if any(f.fact_type == "measurement" for f in results):
        refresh(db, patient.id)
    return len(results)


def _changed_fields(original: dict, fixed: dict, fields) -> dict:
    changes = {key: fixed.get(key) for key in fields if fixed.get(key) != original.get(key)}
    if "date" in changes:
        # Без точности обработчик дат принял бы начало месяца или года за точный день.
        changes["precision"] = fixed["precision"]
    if {"label", "fact_type"}.intersection(changes) and fixed.get("code"):
        # При переносе синоним уже может относиться к другому понятию.
        changes["code"] = fixed["code"]
    return changes


def _saved(db: Session, patient: Patient) -> Iterator[tuple[UUID, Proposal, str | None]]:
    # Передаём решение относительно версии, которую видел проверяющий. После смены
    # источников автоматический перенос статуса не считается новой ручной проверкой.
    previous = aliased(Fact)
    rows = db.execute(
        select(Fact, previous.value, IngestionRun.report)
        .join(IngestionRun, Fact.ingestion_run_id == IngestionRun.id)
        .join(previous, Fact.supersedes_id == previous.id)
        .where(
            Fact.patient_id == patient.id,
            Fact.is_current,
            previous.patient_id == patient.id,
            IngestionRun.kind == "fact_review",
            Fact.logical_key.startswith("extracted:"),
        )
    )
    for fact, original, report in rows:
        decision = Proposal(
            id=fact.supersedes_id,
            version=fact.version - 1,
            status=fact.confirmation_status,
            changes=_changed_fields(original, fact.value, report["changed_fields"]),
        )
        yield fact.id, decision, original.get("precision")


def _validate(db: Session, patient: Patient, items: list[Proposal]) -> list[Proposal]:
    # Все исправления в файле проверяем по одному снимку действующего словаря.
    with active_catalog(db):
        return _validate_items(db, patient, items)


def _validate_items(db: Session, patient: Patient, items: list[Proposal]) -> list[Proposal]:
    facts = {f.id: f for f in load_facts(db, patient.id)}
    seen = set()
    checked = []
    for item in items:
        if item.id in seen:
            raise ValueError("Повторяющийся факт")
        seen.add(item.id)
        fact = facts.get(item.id)
        if (
            not fact
            or fact.version != item.version
            or not all(s.fragment.document.is_current for s in fact.sources)
        ):
            raise StaleFact("Версия факта недоступна в этой карте. Сверьте файл с текущими данными")
        # Комментарии, отметки о сверке цитаты и имя проверяющего не переносятся.
        check_transition(fact, item.status)
        Review(status=item.status, changes=item.changes, reviewer=db.info["actor"])
        if item.changes:
            fixed = corrected_value(fact.value, item.changes)
            changes = _changed_fields(fact.value, fixed, item.changes)
            if not changes:
                raise ValueError("Нет изменений для переноса")
            item = item.model_copy(update={"changes": changes})
        checked.append(item)
    return checked


def export_decisions(db: Session, patient: Patient, body: Export) -> Transfer:
    lock_patient(db, patient.id)
    drafts = _validate(db, patient, body.drafts)
    replaced = {item.id for item in drafts}
    if body.include_saved:
        drafts.extend(item for key, item, _ in _saved(db, patient) if key not in replaced)
    return Transfer(format="clinical.fact-decisions.v1", patient_id=patient.id, decisions=drafts)


def import_decisions(db: Session, patient: Patient, body: Transfer) -> dict:
    if patient.id != body.patient_id:
        raise StaleFact("Этот файл относится к другой карте")
    lock_patient(db, patient.id)
    existing = {item.id: (item, precision) for _, item, precision in _saved(db, patient)}
    if len({item.id for item in body.decisions}) != len(body.decisions):
        raise ValueError("Повторяющийся факт")
    pending = [item for item in body.decisions if not _already_saved(existing.get(item.id), item)]
    return {"drafts": _validate(db, patient, pending), "unchanged": len(body.decisions) - len(pending)}


def _already_saved(previous: tuple[Proposal, str | None] | None, incoming: Proposal) -> bool:
    if not previous:
        return False
    saved, precision = previous
    if incoming.version != saved.version or incoming.status != saved.status:
        return False
    fields = incoming.changes
    if "date" in fields and "precision" not in fields and saved.changes.get("precision") == precision:
        # Старые выгрузки опускали неизменившуюся точность. Сравниваем только
        # с уже принятым решением той же версии, не достраивая новые черновики.
        fields = {**fields, "precision": precision}
    return fields == saved.changes
