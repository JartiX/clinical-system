"""Проверка выбранных версий и перенос предложений по одной карте."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from ..extraction.pipeline import refresh
from ..models import Fact, IngestionRun, Patient
from .overview import overview
from .repository import StaleFact, load_facts, lock_patient, review_fact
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


def _saved(db: Session, patient: Patient) -> dict[UUID, Proposal]:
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
    return {
        fact.id: Proposal(
            id=fact.supersedes_id,
            version=fact.version - 1,
            status=fact.confirmation_status,
            changes={
                key: fact.value.get(key)
                for key in report["changed_fields"]
                if fact.value.get(key) != original.get(key)
            },
        )
        for fact, original, report in rows
    }


def _validate(db: Session, patient: Patient, items: list[Proposal]) -> list[Proposal]:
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
        Review(status=item.status, changes=item.changes, reviewer=db.info["actor"])
        if item.changes:
            fixed = corrected_value(fact.value, item.changes)
            changes = {k: fixed[k] for k in item.changes if fixed[k] != fact.value.get(k)}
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
        drafts.extend(item for key, item in _saved(db, patient).items() if key not in replaced)
    return Transfer(format="clinical.fact-decisions.v1", patient_id=patient.id, decisions=drafts)


def import_decisions(db: Session, patient: Patient, body: Transfer) -> dict:
    if patient.id != body.patient_id:
        raise StaleFact("Этот файл относится к другой карте")
    lock_patient(db, patient.id)
    existing = {item.id: item for item in _saved(db, patient).values()}
    if len({item.id for item in body.decisions}) != len(body.decisions):
        raise ValueError("Повторяющийся факт")
    pending = [item for item in body.decisions if existing.get(item.id) != item]
    return {"drafts": _validate(db, patient, pending), "unchanged": len(body.decisions) - len(pending)}
