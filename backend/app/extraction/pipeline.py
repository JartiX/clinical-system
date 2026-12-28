"""Извлечение на актуальных версиях документов и согласование изменений с проверкой врача."""

import uuid
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..facts.repository import (
    evidence,
    fact_key,
    latest_facts,
    lock_patient,
    matching_decision,
    reconcile,
    restored_facts,
    source_key,
    text_documents,
)
from ..model_gateway import Gateway, GatewayError, route_for
from ..models import Document, Fact, IngestionRun, Patient
from .model import model_candidates
from .rules import derive_bmi, derive_qtc, extract, observation_codes


def _same_mention(item, candidate):
    """Повтор того же упоминания не должен заново открывать отклонённый факт."""
    if item["fact_type"] != candidate["fact_type"] or item.get("code") != candidate.get("code"):
        return False
    if not (item["start"] < candidate["end"] and candidate["start"] < item["end"]):
        return False
    return all(
        item.get(field) is None or candidate.get(field) is None or item[field] == candidate[field]
        for field in ("dose", "date", "amount", "negated", "author", "action", "intent")
    )


def merge_proposals(candidates, proposals):
    """Модель уточняет спорное место. Отсутствие ответа не отменяет найденное локально."""
    for raw in proposals:
        proposal = raw.copy()
        assertion = proposal.pop("_assertion_start", None)
        enrich = proposal.pop("_enrich_start", None)
        matches = [
            item
            for item in candidates
            if _same_mention(item, proposal) and (assertion is None or item["end"] > assertion)
        ]
        if proposal.get("subject") in {"other", "unclear"}:
            for item in matches:
                item.update(review_reason="subject", subject=proposal["subject"])
            if proposal["subject"] == "other":
                continue
        if not matches:
            candidates.append(proposal)
        elif (
            len(matches) == 1
            and matches[0]["start"] == enrich
            and proposal.get("subject") not in {"other", "unclear"}
        ):
            # Уточнение не подменяет исходное извлечение и не меняет его логический ключ.
            item = matches[0]
            addition = {
                key: proposal[key]
                for key in ("frequency", "dose", "date", "reason")
                if proposal.get(key) and not item.get(key)
            }
            if addition:
                if "date" in addition:
                    addition["precision"] = proposal["precision"]
                item["model_suggestion"] = addition
                item["review_reason"] = item.get("review_reason") or "meaning"
                item["evidence"] = [
                    *(item.get("evidence") or [{"start": item["start"], "end": item["end"]}]),
                    {"start": proposal["start"], "end": proposal["end"]},
                ]
        for item in matches:
            if proposal.get("uncertain") and not item.get("uncertain"):
                item["review_reason"] = "meaning"
            if item.get("review_reason") == "subject" and proposal.get("subject") == "patient":
                item["subject"] = "patient"


def _collect(doc, candidates, values, evidence_map, report):
    for item in candidates:
        sources = evidence(doc, item)
        if not sources:
            report["rejected"] += 1
            continue
        value = {
            k: v
            for k, v in item.items()
            if k not in {"start", "end", "evidence", "fragment_id", "ecg_block", "ambiguous_pair"}
        }
        value.setdefault("source_method", "rules")
        value.setdefault("negated", False)
        value.setdefault("uncertain", False)
        value["known_at"] = doc.doc_date.isoformat() if doc.doc_date else None
        key = fact_key(value, doc.logical_key)
        existing = values.setdefault(key, value)
        if value.get("review_reason"):
            existing.update(review_reason=value["review_reason"], subject=value.get("subject", "patient"))
        if value.get("model_suggestion"):
            existing["model_suggestion"] = value["model_suggestion"]
        for src in sources:
            evidence_map[key][source_key(src)] = src


def _measurements_with_decisions(doc, candidates, previous, restored, restored_sources):
    """Расчётное значение не может пережить отклонение его основания."""
    measurements = []
    for candidate in candidates:
        if candidate["fact_type"] != "measurement":
            continue
        key = fact_key(candidate, doc.logical_key)
        value = candidate
        sources = evidence(doc, candidate)
        decision = matching_decision(
            previous.get(key), restored.get(key), restored_sources, {source_key(s) for s in sources}
        )
        if decision and decision.confirmation_status != "unconfirmed":
            if decision.confirmation_status == "rejected":
                continue
            value = {
                **decision.value,
                "input_corrected": decision.confirmation_status == "corrected",
                **{
                    k: candidate[k]
                    for k in ("start", "end", "ecg_block", "evidence", "ambiguous_pair")
                    if k in candidate
                },
            }
        if value.get("review_reason"):
            continue
        if value["fact_type"] == "measurement" and value.get("amount") is not None:
            fragments = {s.fragment_id for s in sources if s.quote_start <= candidate["start"] < s.quote_end}
            if len(fragments) != 1:
                continue
            value = {**value, "fragment_id": next(iter(fragments))}
            measurements.append(value)
    return measurements


def extract_patient(
    session: Session,
    patient: Patient,
    *,
    use_model=False,
    agent="web",
    retry_only=False,
    run=None,
    restored_sources=frozenset(),
    restored_fact_ids=None,
    model_documents=None,
) -> dict:
    patient = lock_patient(session, patient.id)
    route = route_for(patient.data_class)
    if use_model and not route:
        raise ValueError("Для этого класса данных не настроен разрешённый шлюз")
    gateway = Gateway(route, patient.data_class) if use_model else None
    docs = list(session.scalars(text_documents(patient.id).options(selectinload(Document.fragments))))
    if retry_only and run is None and not any(doc.extraction_status == "model_failed" for doc in docs):
        raise ValueError("Нет документов для повторной обработки")
    if run is None:
        run = IngestionRun(
            id=uuid.uuid4(), patient_id=patient.id, kind="extraction", agent=agent, status="running"
        )
        session.add(run)
        session.flush()
    report = {
        "documents": len(docs),
        "created": 0,
        "updated": 0,
        "retired": 0,
        "unchanged": 0,
        "rejected": 0,
        "model_failed": 0,
        "model_calls": [],
        "failed_documents": [],
    }
    values, evidence_map, keep_model, keep_failed = {}, defaultdict(dict), set(), set()
    previous = latest_facts(session, patient)
    restored = restored_facts(session, patient, previous, restored_sources, restored_fact_ids)
    for doc in docs:
        try:
            candidates = [c for c in extract(doc.text, doc.doc_date, doc.doc_type) if not c.get("derived")]
        except (ValueError, ArithmeticError, IndexError, KeyError):
            doc.extraction_status = "failed"
            report["failed_documents"].append({"id": str(doc.id), "reason": "invalid_document"})
            keep_failed.update(fr.id for fr in doc.fragments)
            continue
        # Несколько показаний одного дня не обязаны быть одним измерением.
        for item in candidates:
            if item["fact_type"] == "measurement" and item.get("code") in observation_codes():
                item["measurement_position"] = item["start"]
        retry = doc.extraction_status == "model_failed"
        # У запроса есть фиксированный состав. Новые и изменённые документы в него не входят.
        requested = gateway and (model_documents is None or str(doc.id) in model_documents)
        if not retry or requested:
            doc.extraction_status = "done"
        if requested and (not retry_only or retry):
            try:
                from_model, rejected = model_candidates(doc, gateway, candidates)
            except GatewayError as exc:
                doc.extraction_status = "model_failed"
                report["model_failed"] += 1
                report["failed_documents"].append({"id": str(doc.id), "reason": str(exc)})
            else:
                report["rejected"] += rejected
                merge_proposals(candidates, from_model)
        else:
            keep_model.update(fr.id for fr in doc.fragments)
        if doc.extraction_status == "model_failed":
            keep_model.update(fr.id for fr in doc.fragments)
        for candidate in candidates:
            prior = previous.get(fact_key(candidate, doc.logical_key))
            if (
                prior
                and prior.is_current
                and prior.value.get("review_reason")
                and not candidate.get("review_reason")
                and {source_key(s) for s in prior.sources}.intersection(
                    source_key(s) for s in evidence(doc, candidate)
                )
            ):
                candidate.update(review_reason=prior.value["review_reason"], subject=prior.value.get("subject"))
                if prior.value.get("model_suggestion"):
                    candidate["model_suggestion"] = prior.value["model_suggestion"]
                    ids = {fr.id for fr in doc.fragments}
                    candidate["evidence"] = [
                        {"start": s.quote_start, "end": s.quote_end} for s in prior.sources if s.fragment_id in ids
                    ]
        measurements = _measurements_with_decisions(doc, candidates, previous, restored, restored_sources)
        candidates.extend(derive_bmi(measurements))
        for calculation in derive_qtc(measurements):
            candidates.append({**calculation, "measurement_position": calculation["start"]})
        _collect(doc, candidates, values, evidence_map, report)
    if gateway:
        report["model_calls"] = gateway.calls
    reconcile(
        session,
        patient,
        run,
        docs,
        previous,
        values,
        evidence_map,
        keep_model,
        report,
        restored_sources,
        keep_failed=keep_failed,
        restored=restored,
    )
    run.report = report
    run.status = "partial" if report["failed_documents"] else "done"
    run.finished_at = datetime.now(UTC)
    session.flush()
    return report


def refresh(
    session: Session, patient_id: uuid.UUID, *, restored_sources=frozenset(), restored_fact_ids=None
) -> None:
    """Обычная правка или загрузка никогда не инициирует платный вызов."""
    patient = session.get(Patient, patient_id)
    if session.scalar(text_documents(patient_id).with_only_columns(Document.id).limit(1)) or session.scalar(
        select(Fact.id)
        .where(Fact.patient_id == patient_id, Fact.logical_key.startswith("extracted:"), Fact.is_current.is_(True))
        .limit(1)
    ):
        extract_patient(
            session, patient, agent="local", restored_sources=restored_sources, restored_fact_ids=restored_fact_ids
        )
