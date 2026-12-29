"""Извлечение на актуальных версиях документов и согласование изменений с проверкой врача."""

import uuid
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..assistant.hints import collect as collect_hints
from ..assistant.hints import related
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
from ..model_privacy import sources_match
from ..models import Document, Fact, IngestionRun, Patient
from .catalog import active_catalog, catalog_revision
from .model import InterruptedExtraction, model_candidates
from .rules import derive_bmi, derive_qtc, extract, observation_codes


def _same_mention(item, candidate):
    """Повтор того же упоминания не должен заново открывать отклонённый факт."""
    if not item.get("code") and item["label"].casefold() != candidate["label"].casefold():
        return False
    if item["fact_type"] != candidate["fact_type"] or item.get("code") != candidate.get("code"):
        return False
    if not (item["start"] < candidate["end"] and candidate["start"] < item["end"]):
        return False
    return all(
        item.get(field) is None or candidate.get(field) is None or item[field] == candidate[field]
        for field in ("dose", "date", "amount", "negated", "action", "intent")
    )


def _add_span(item: dict, span: dict):
    """Более полная цитата замещает вложенную, самостоятельные основания сохраняются."""
    quotes = item.setdefault("evidence", [{"start": item["start"], "end": item["end"]}])
    if any(q["start"] <= span["start"] and span["end"] <= q["end"] for q in quotes):
        return
    quotes[:] = [q for q in quotes if not (span["start"] <= q["start"] and q["end"] <= span["end"])]
    quotes.append(span)


def merge_proposals(candidates, proposals):
    """Модель уточняет спорное место. Отсутствие ответа не отменяет найденное локально."""
    for raw in proposals:
        proposal = raw.copy()
        assertion = proposal.pop("_assertion_start", None)
        enrich = proposal.pop("_enrich_start", None)
        context = proposal.pop("_subject_evidence", None)
        polarity = proposal.pop("_polarity_start", None)
        interpretation = proposal.pop("_interpret_start", None)
        if polarity is not None or interpretation is not None:
            targets = [
                item
                for item in candidates
                if item["start"] == (polarity if polarity is not None else interpretation)
                and item.get("code") == proposal.get("code")
                and item["fact_type"] == proposal["fact_type"]
                and item["author"] == proposal["author"]
            ]
            if len(targets) == 1 and not context and proposal.get("subject", "patient") == "patient":
                target = targets[0]
                target.setdefault("review_reason", "meaning")
                change = {"negated": proposal["negated"]}
                if proposal["fact_type"] == "medication":
                    change["action"] = proposal["action"]
                if interpretation is not None:
                    change.update(intent=proposal["intent"])
                    for name in ("frequency", "dose", "reason"):
                        if proposal.get(name) and not target.get(name):
                            change[name] = proposal[name]
                target["model_suggestion"] = change
                target["negation_scope"] = proposal.get("negation_scope")
                _add_span(target, {"start": proposal["start"], "end": proposal["end"]})
            continue
        matches = [
            item
            for item in candidates
            if _same_mention(item, proposal) and (assertion is None or item["end"] > assertion)
        ]
        # Другая роль, предложенная для того же места, не должна создавать второй факт.
        if matches:
            matches = [item for item in matches if item.get("author") == proposal.get("author")]
            if not matches:
                continue
        if context:
            # Соседняя реплика уточняет ровно один существующий факт. Новые факты по ней не создаём.
            if len(matches) != 1:
                continue
            _add_span(matches[0], context)
        if proposal.get("review_reason") == "subject" or proposal.get("subject") in {"other", "unclear"}:
            for item in matches:
                item.update(
                    review_reason="subject",
                    subject="unclear" if proposal["subject"] == "patient" else proposal["subject"],
                )
                item["model_subject"] = proposal["subject"]
            if not matches and (
                proposal.get("subject") == "unclear" and proposal.get("author") == "informant"
                and proposal.get("review_reason") == "subject" and proposal.get("term_candidate")
                and proposal.get("fact_type") in {"symptom", "event"} and not context
            ):
                # Сохраняем рассказ информанта для проверки принадлежности без автоматической привязки к пациенту.
                candidates.append(proposal)
            if proposal["subject"] == "other" or not matches:
                continue
        if not matches:
            # Диагноз допускается только как уже найденная запись в источнике.
            if proposal["fact_type"] == "diagnosis":
                continue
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
                item["model_suggestion"] = {**item.get("model_suggestion", {}), **addition}
                item["review_reason"] = item.get("review_reason") or "meaning"
                item["evidence"] = [
                    *(item.get("evidence") or [{"start": item["start"], "end": item["end"]}]),
                    {"start": proposal["start"], "end": proposal["end"]},
                ]
        for item in matches:
            if issue := proposal.get("quality_issue"):
                item.setdefault("quality_issue", issue)
                item.setdefault("review_reason", "meaning")
            if proposal.get("negation_scope") == "frequency" and item.get("model_suggestion"):
                item["negation_scope"] = "frequency"
            if proposal.get("uncertain") and not item.get("uncertain"):
                item.setdefault("review_reason", "meaning")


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
        for key_name in ("model_subject", "model_suggestion", "negation_scope", "alias_candidate", "quality_issue"):
            if key_name in value:
                existing[key_name] = value[key_name]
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
        if value.get("review_reason") or value.get("subject", "patient") != "patient":
            continue
        if value["fact_type"] == "measurement" and value.get("amount") is not None:
            position = candidate.get("measurement_position", candidate["start"])
            fragments = {s.fragment_id for s in sources if s.quote_start <= position < s.quote_end}
            if len(fragments) != 1:
                continue
            value = {**value, "fragment_id": next(iter(fragments))}
            measurements.append(value)
    return measurements


def _bind_occurrences(doc, candidates, previous):
    """Сохранить привязку к исходной цитате при расширении базового словаря и разборе замеров."""
    fragments = {part.id for part in doc.fragments}
    # Ранее повтор с явным названием получал координату начала общей фразы.
    used = set()
    for item in candidates:
        span = item.pop("_literal_span", None)
        if span and "term_position" not in item and item.get("code"):
            start, end = span
            bound = {"term_position": start, "term_literal": doc.text[start:end]}
            key = fact_key({**item, **bound}, doc.logical_key)
            prior = previous.get(key)
            if prior and prior.is_current and any(
                src.fragment_id in fragments and src.quote_start <= start and end <= src.quote_end
                for src in prior.sources
            ):
                item.update(bound, dictionary_match=True)
                item.setdefault("review_reason", "meaning")
                for src in prior.sources:
                    if src.fragment_id in fragments:
                        _add_span(item, {"start": src.quote_start, "end": src.quote_end})
        if item["fact_type"] != "measurement":
            continue
        if item.get("code") in observation_codes():
            item.setdefault("measurement_position", item["start"])
        if item.get("measurement_position", item["start"]) != item["start"]:
            legacy = item.copy()
            legacy.pop("measurement_position")
            if item.get("code") in observation_codes():
                legacy["measurement_position"] = item["start"]
            key = fact_key(legacy, doc.logical_key)
            prior = previous.get(key)
            if prior and key not in used and prior.confirmation_status != "unconfirmed":
                # У прежнего результата должна быть ровно та же исходная фраза.
                legacy.pop("evidence", None)
                if {source_key(s) for s in evidence(doc, legacy)}.intersection(
                    source_key(s) for s in prior.sources
                ):
                    item.pop("measurement_position", None)
                    item.pop("evidence", None)
                    if "measurement_position" in legacy:
                        item["measurement_position"] = legacy["measurement_position"]
        used.add(fact_key(item, doc.logical_key))


def _subject_key(doc, candidate, previous):
    """У одинаковых утверждений о разных людях должны быть разные решения."""
    key = fact_key(candidate, doc.logical_key)
    if (
        "term_position" in candidate
        or "measurement_position" in candidate
        or (not previous and candidate.get("review_reason") != "subject")
    ):
        return key
    position = candidate["start"]
    separate = fact_key({**candidate, "subject_position": position}, doc.logical_key)
    if separate in previous:
        candidate["subject_position"] = position
        return separate
    if candidate.get("review_reason") == "subject":
        prior = previous.get(key)
        if prior and prior.confirmation_status != "unconfirmed":
            # Ранее принятое решение относится только к совпадающей цитате.
            anchors = {
                source_key(s) for s in evidence(doc, candidate) if s.quote_start <= position < s.quote_end
            }
            if anchors.intersection(source_key(s) for s in prior.sources):
                return key
        candidate["subject_position"] = position
        return separate
    return key


def extract_patient(session: Session, patient: Patient, **options) -> dict:
    with active_catalog(session):
        return _extract_patient(session, patient, **options)


def _extract_patient(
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
    revision = catalog_revision() if use_model else None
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
        _bind_occurrences(doc, candidates, previous)
        local_count = len(candidates)
        retry = doc.extraction_status == "model_failed"
        # У запроса есть фиксированный состав. Новые и изменённые документы в него не входят.
        requested = gateway and (model_documents is None or str(doc.id) in model_documents)
        if not retry or requested:
            doc.extraction_status = "done"
        if requested and (not retry_only or retry):
            if not retry_only:
                doc.model_cursor = 0
                doc.model_catalog = None
            elif doc.model_cursor:
                # Предыдущие части уже сохранены и не участвуют в повторном вызове.
                keep_model.update(fr.id for fr in doc.fragments)
            try:
                if not sources_match(session, patient, [doc.id]):
                    raise GatewayError("blocked")
                if doc.model_cursor and doc.model_catalog != revision:
                    # Не тратим бюджет на повтор с начала без явного выбора врача.
                    raise GatewayError("catalog_changed")
                from_model, rejected = model_candidates(doc, gateway, candidates)
            except GatewayError as exc:
                if isinstance(exc, InterruptedExtraction):
                    doc.model_cursor = exc.cursor
                    doc.model_catalog = revision if exc.cursor else None
                    report["rejected"] += exc.discarded
                    _merge_checked(session, doc, previous, candidates, exc.items, report)
                doc.extraction_status = "model_failed"
                report["model_failed"] += 1
                report["failed_documents"].append(
                    {
                        "id": str(doc.id),
                        "reason": str(exc),
                        "processed": doc.model_cursor,
                        "total": len(doc.text),
                    }
                )
            else:
                doc.model_cursor = 0
                doc.model_catalog = None
                report["rejected"] += rejected
                _merge_checked(session, doc, previous, candidates, from_model, report)
            report["model_parts"] = len(gateway.calls)
        else:
            keep_model.update(fr.id for fr in doc.fragments)
        if doc.extraction_status == "model_failed":
            keep_model.update(fr.id for fr in doc.fragments)
        if requested:
            report["model_added"] = report.get("model_added", 0) + len(candidates) - local_count
            report["model_refined"] = report.get("model_refined", 0) + sum(
                bool(item.get("model_subject") or item.get("model_suggestion"))
                for item in candidates[:local_count]
            )
        for candidate in candidates:
            prior = previous.get(_subject_key(doc, candidate, previous))
            if (
                prior
                and prior.is_current
                and prior.value.get("review_reason")
                and {source_key(s) for s in prior.sources}.intersection(
                    source_key(s) for s in evidence(doc, candidate)
                )
            ):
                if prior.value["review_reason"] == "subject" and not candidate.get("model_subject"):
                    candidate.update(review_reason="subject", subject=prior.value.get("subject", "unclear"))
                else:
                    candidate.setdefault("review_reason", prior.value["review_reason"])
                # При локальном перерасчёте и сбое маршрута не утрачиваем основания для проверки.
                retained = {
                    k: prior.value[k]
                    for k in ("model_suggestion", "model_subject", "negation_scope", "alias_candidate", "quality_issue")
                    if k in prior.value and k not in candidate
                    and not (
                        k == "quality_issue" and prior.value[k] == "not_repeated"
                        and candidate.get("source_method") == "model"
                    )
                    and (k != "alias_candidate" or (
                        not candidate.get("code") and candidate.get("subject", "patient") == "patient"
                        and candidate.get("review_reason") != "subject"
                    ))
                }
                if retained:
                    candidate.update(retained)
                    ids = {fr.id for fr in doc.fragments}
                    for src in prior.sources:
                        if src.fragment_id in ids:
                            _add_span(candidate, {"start": src.quote_start, "end": src.quote_end})
        measurements = _measurements_with_decisions(doc, candidates, previous, restored, restored_sources)
        candidates.extend(derive_bmi(measurements))
        for calculation in derive_qtc(measurements):
            candidates.append({**calculation, "measurement_position": calculation["start"]})
        _collect(doc, candidates, values, evidence_map, report)
    if gateway:
        report["model_calls"] = gateway.calls
        report["masked_parts"] = sum(bool(call.get("masked")) for call in gateway.calls)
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


def _merge_checked(session, doc, previous, candidates, items, report):
    ids = collect_hints(session, doc, items, previous, focused=False)
    if ids:
        report["hints"] = report.get("hints", 0) + len(ids)
    merge_proposals(candidates, [
        item for item in items
        if not (prior := related(doc, item, previous)) or prior.confirmation_status == "unconfirmed"
    ])


def refresh(
    session: Session, patient_id: uuid.UUID, *, restored_sources=frozenset(), restored_fact_ids=None
) -> None:
    """Обычная правка или загрузка никогда не инициирует платный вызов."""
    patient = session.get(Patient, patient_id)
    if session.scalar(text_documents(patient_id).with_only_columns(Document.id).limit(1)) or session.scalar(
        select(Fact.id)
        .where(
            Fact.patient_id == patient_id,
            Fact.logical_key.startswith("extracted:"),
            Fact.is_current.is_(True),
        )
        .limit(1)
    ):
        extract_patient(
            session,
            patient,
            agent="local",
            restored_sources=restored_sources,
            restored_fact_ids=restored_fact_ids,
        )
