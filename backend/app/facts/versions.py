"""Запись версий и решение врача с блокировкой карты и сохранением истории."""

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..assistant.hint_resolution import catalog_state
from ..assistant.hint_versions import follow_versions
from ..models import Fact, FactSource, IngestionRun, Patient
from .schema import Review, corrected_value


class StaleFact(ValueError):
    pass


def lock_patient(session: Session, patient_id: uuid.UUID):
    # Все изменения карты берут блокировку в одном порядке, включая правки и отзыв файла.
    return session.scalars(select(Patient).where(Patient.id == patient_id).with_for_update()).one()


def is_text_fact(fact: Fact) -> bool:
    return fact.logical_key.startswith("extracted:") and "source_method" in fact.value


def _day(value):
    return date.fromisoformat(value) if value else None


def save_version(
    session: Session,
    run: IngestionRun,
    key: str,
    data_class: str,
    value: dict,
    sources: list[FactSource],
    previous: Fact | None,
    *,
    status="unconfirmed",
) -> Fact:
    if not sources:
        raise ValueError("Нельзя сохранить факт без цитаты")
    if previous:
        previous.is_current = False
    method = value["source_method"]
    epistemic = {"patient": "patient_reported", "informant": "informant_reported"}.get(
        value["author"], "model_extracted" if method == "model" else "rule_derived"
    )
    fact = Fact(
        id=uuid.uuid4(),
        patient_id=run.patient_id,
        ingestion_run_id=run.id,
        logical_key=key,
        data_class=data_class,
        version=previous.version + 1 if previous else 1,
        is_current=True,
        supersedes_id=previous.id if previous else None,
        confirmation_status=status,
        created_by=run.agent,
        fact_type=value["fact_type"],
        code=value.get("code"),
        negated=value["negated"],
        occurred_start=_day(value.get("date")),
        occurred_end=_day(value.get("end_date")),
        occurred_precision=value["precision"],
        known_at=_day(value.get("known_at")),
        epistemic_status=epistemic,
        value=value,
        sources=[
            FactSource(
                fragment_id=s.fragment_id, quote_start=s.quote_start, quote_end=s.quote_end, quote=s.quote
            )
            for s in sources
        ],
    )
    session.add(fact)
    return fact


def check_transition(fact: Fact, status: str) -> None:
    """Исправленный факт уже проверен. Новая версия требует изменения решения или полей."""
    previous = fact.confirmation_status
    if status == "confirmed" and previous in {"confirmed", "corrected"}:
        raise StaleFact("Факт уже принят. Чтобы изменить сведения, откройте пересмотр решения.")
    if status == "rejected" and previous == "rejected":
        raise StaleFact("Факт уже отклонён. Повторно отклонять его не требуется.")


def review_fact(session: Session, fact_id: uuid.UUID, decision: Review) -> Fact:
    owner = session.scalar(select(Fact.patient_id).where(Fact.id == fact_id))
    if owner is None:
        raise LookupError("Факт не найден")
    lock_patient(session, owner)
    fact = session.scalar(select(Fact).where(Fact.id == fact_id).execution_options(populate_existing=True))
    if not fact or not is_text_fact(fact):
        raise LookupError("Факт не найден")
    if not fact.is_current or any(not s.fragment.document.is_current for s in fact.sources):
        raise StaleFact("Факт изменился. Обновите карту и проверьте актуальную версию")
    check_transition(fact, decision.status)
    value = dict(fact.value)
    if value.get("review_reason") and decision.status != "rejected":
        if not decision.verified_context:
            raise ValueError("Подтвердите смысл цитаты и её принадлежность пациенту")
        value.pop("review_reason")
        value["subject"] = "patient"
    if decision.changes or value.get("term_candidate") and decision.status != "rejected":
        from ..extraction.catalog import active_catalog, terms

        with active_catalog(session):
            if decision.changes:
                value = corrected_value(value, decision.changes)
            if (
                value.get("term_candidate")
                and not value.get("code")
                and not {"label", "fact_type"}.intersection(decision.changes)
            ):
                # При подтверждении действуют те же ограничения на код и единицу, что в подсказке.
                state, term = catalog_state(value, terms())
                if state == "recognized":
                    value.update(code=term.code, label=term.label, dictionary_match=True)
    value.pop("model_suggestion", None)
    value.pop("review_advice", None)
    if {"fact_type", "label"}.intersection(decision.changes):
        # Синоним из старого извлечения мог относиться к другому понятию.
        value.pop("alias_candidate", None)
    if value.get("code") or decision.status == "rejected":
        value.pop("alias_candidate", None)
    value.pop("model_subject", None)
    value.pop("quality_issue", None)
    value.pop("previous_quality_issue", None)
    value.pop("review_not_repeated", None)
    value.pop("negation_scope", None)
    value.update(reviewer=decision.reviewer, review_note=decision.note)
    run = IngestionRun(
        id=uuid.uuid4(),
        patient_id=owner,
        kind="fact_review",
        agent=decision.reviewer,
        status="done",
        finished_at=datetime.now(UTC),
    )
    session.add(run)
    session.flush()
    new = save_version(
        session, run, fact.logical_key, fact.data_class, value, fact.sources, fact, status=decision.status
    )
    follow_versions(session, {fact.id: new})
    run.report = {
        "status": decision.status,
        "fact_id": str(new.id),
        "version": new.version,
        "changed_fields": sorted(decision.changes),
    }
    if (
        decision.status == "confirmed"
        and fact.confirmation_status == "unconfirmed"
        and not fact.value.get("review_reason")
        and not decision.changes
        and value.get("code") == fact.code
        and value.get("label") == fact.value.get("label")
    ):
        # Утверждение и привязка к источнику остались прежними. Сохраняем адрес
        # уже выполненной сверки. При правке, смене источника или возврате из
        # отклонённых этот адрес не наследуется.
        run.report = {**run.report, "comparison_origin": str(fact.id)}
    session.flush()
    return new


def latest_facts(session, patient):
    latest = (
        select(Fact.logical_key, func.max(Fact.version).label("version"))
        .where(
            Fact.patient_id == patient.id,
            Fact.logical_key.startswith("extracted:"),
            Fact.value.has_key("source_method"),
        )
        .group_by(Fact.logical_key)
        .subquery()
    )
    old = session.scalars(
        select(Fact)
        .join(latest, (Fact.logical_key == latest.c.logical_key) & (Fact.version == latest.c.version))
        .where(Fact.patient_id == patient.id)
        .options(selectinload(Fact.sources))
    )
    return {fact.logical_key: fact for fact in old}


def restored_facts(session, patient, previous, restored_sources, restored_fact_ids):
    if not restored_sources:
        return {}
    # В старых отчётах нет списка версий. Для них доступна только последняя версия.
    if restored_fact_ids is None:
        return previous
    snapshots = session.scalars(
        select(Fact)
        .where(Fact.patient_id == patient.id, Fact.id.in_(restored_fact_ids))
        .options(selectinload(Fact.sources))
    )
    return {fact.logical_key: fact for fact in snapshots if is_text_fact(fact)}
