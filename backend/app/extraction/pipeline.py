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
    nested_quotes,
    reconcile,
    restored_facts,
    source_key,
    text_documents,
)
from ..model_gateway import Gateway, GatewayError, route_for
from ..model_privacy import sources_match
from ..models import Document, Fact, IngestionRun, Patient
from .catalog import active_catalog, catalog_revision, relevant_revision, term_key
from .measurement_values import derive_bmi, derive_qtc, observation_codes
from .model import InterruptedExtraction, model_candidates
from .rules import extract
from .term_matching import normalize_candidate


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
            if (
                item["fact_type"] == "event" and proposal.get("intent") in {"prescription", "mention"}
                and proposal["intent"] != item.get("intent")
            ):
                item.setdefault("review_reason", "meaning")
                item.setdefault("quality_issue", "action")
                item.setdefault("model_suggestion", {})["intent"] = proposal["intent"]
            if issue := proposal.get("quality_issue"):
                item.setdefault("quality_issue", issue)
                item.setdefault("review_reason", "meaning")
            if proposal.get("negation_scope") == "frequency" and item.get("model_suggestion"):
                item["negation_scope"] = "frequency"
            if proposal.get("uncertain") and not item.get("uncertain"):
                item.setdefault("review_reason", "meaning")


def _same_assertion(doc, old, new):
    """Допустимы уточнение дозы и привязка ко дню документа, но не два разных события."""
    if old["fact_type"] != new["fact_type"] or old.get("subject", "patient") != new.get("subject", "patient"):
        return False
    for field in ("term_position", "dose", "date"):
        if old.get(field) is not None and new.get(field) is not None and old[field] != new[field]:
            return False
    if old.get("date") != new.get("date"):
        dated = old if old.get("date") else new
        if not doc.doc_date or dated["date"] != doc.doc_date.isoformat() or dated["precision"] != "day":
            return False
    elif old["precision"] != new["precision"]:
        return False

    def comparable(item):
        value = {"negated": False, "uncertain": False, **item}
        for field in ("date", "precision", "dose", "term_position"):
            value.pop(field, None)
        if not value.get("code"):
            value["label"] = term_key(value["label"])
            value["code"], _ = normalize_candidate(value["fact_type"], value["label"])
        return fact_key(value, doc.logical_key)

    return comparable(old) == comparable(new)


def _bind_repeats(doc, candidates, previous):
    """Переиспользуем цепочку версий только при однозначном совпадении в обе стороны."""
    _separate_events(doc, candidates, previous)
    keys = [_subject_key(doc, item, previous) for item in candidates]
    reserved = set(keys)
    by_fragment = defaultdict(list)
    for key, fact in previous.items():
        if fact.is_current and key not in reserved and not fact.value.get("derived") and len(fact.sources) == 1:
            by_fragment[fact.sources[0].fragment_id].append(fact)
    matches = defaultdict(list)
    for key, item in zip(keys, candidates):
        if key in previous:
            continue
        spans = evidence(doc, item)
        if len(spans) != 1:
            continue
        span = spans[0]
        possible = []
        for fact in by_fragment[span.fragment_id]:
            old = fact.sources[0]
            if not nested_quotes(old, span):
                continue
            if _same_assertion(doc, fact.value, item):
                possible.append(fact)
        if len(possible) == 1:
            matches[possible[0]].append(item)
    for prior, items in matches.items():
        if len(items) == 1:
            item = items[0]
            item["_repeat_key"] = prior.logical_key
            item.setdefault("review_reason", "meaning")
            if prior.confirmation_status != "unconfirmed":
                # Сохраняем именно проверенные границы цитаты.
                src = prior.sources[0]
                item["evidence"] = [{"start": src.quote_start, "end": src.quote_end}]


def _separate_events(doc, candidates, previous):
    """Разные реплики об одном виде события не доказывают, что оно одно."""
    groups = defaultdict(list)
    for item in candidates:
        if item["fact_type"] == "event" and item.get("code") and "term_position" not in item:
            groups[fact_key(item, doc.logical_key)].append(item)
    for key, group in groups.items():
        prior = previous.get(key)
        by_phrase = {}
        previous_end = None
        last_position = None
        for item in sorted(group, key=lambda it: it["start"]):
            phrase = term_key(doc.text[item["start"]:item["end"]]).rstrip(" .!?")
            # В соседних полях формы результат и исход дополняют тот же эпизод.
            adjoining = (
                previous_end is not None and item["start"] >= previous_end
                and not doc.text[previous_end:item["start"]].strip(" \r\n\t.,;")
            )
            if item.pop("_outcome", False) and adjoining:
                position = last_position
            else:
                position = by_phrase.setdefault(phrase, item["start"])
            previous_end, last_position = item["end"], position
            separate = fact_key({**item, "event_position": position}, doc.logical_key)
            if separate in previous or (
                position != next(iter(by_phrase.values()))
                and (not prior or prior.confirmation_status == "unconfirmed")
            ):
                item["event_position"] = position
                item.setdefault("review_reason", "meaning")
                item.setdefault("quality_issue", "action")


def _keep_reviewed_proposals(session, patient, values, evidence_map, previous, reviewed):
    """Локальный повтор не отменяет уточнение по исходной цитате.

    После уточнения у записи мог измениться код. Для сопоставления берём
    также исходный код из истории, но не переносим его в новое значение.
    """
    by_key = {key: f for key, f in previous.items() if f.id in reviewed}
    if not by_key:
        return
    old_codes = defaultdict(set)
    for key, code in session.execute(
        select(Fact.logical_key, Fact.code).where(
            Fact.patient_id == patient.id, Fact.logical_key.in_(by_key), Fact.code.is_not(None)
        )
    ):
        old_codes[key].add(code)
    links = defaultdict(list)
    for key, value in values.items():
        if value.get("derived") or value.get("source_method") != "rules":
            continue
        candidates = [
            f for old, f in by_key.items()
            if old == key or (
                key not in previous and old not in values and value.get("code") in old_codes[old]
                and f.fact_type == value["fact_type"] and f.value["author"] == value["author"]
                and {source_key(src) for src in f.sources} == evidence_map[key].keys()
                and f.negated == value.get("negated", False)
                and (f.value.get("subject") or "patient") == (value.get("subject") or "patient")
                and all(
                    f.value.get(k) is None or value.get(k) is None or f.value[k] == value[k]
                    for k in ("date", "dose", "amount", "unit", "measurement_position", "term_position")
                )
            )
        ]
        if len(candidates) == 1 and set(evidence_map[key]) <= {source_key(s) for s in candidates[0].sources}:
            links[candidates[0].logical_key].append(key)
    for old, keys in links.items():
        if len(keys) == 1:
            key = keys[0]
            value = values.pop(key)
            reviewed = by_key[old].value.copy()
            for name in ("model_subject", "model_suggestion"):
                if name in value:
                    reviewed[name] = value[name]
            if value.get("quality_issue") and not reviewed.get("quality_issue"):
                reviewed["quality_issue"] = value["quality_issue"]
                reviewed.setdefault("review_reason", "meaning")
            values[old] = reviewed
            evidence_map[old] = evidence_map.pop(key)


def _bind_rule_revisions(values, evidence_map, previous):
    """Переоценка того же понятия правилами не должна дублировать исходную запись.

    Сопоставление после сбора всех источников учитывает и переносы строк, и
    повторные упоминания. Не объединяем две конкурирующие трактовки одного места.
    """
    index = defaultdict(set)
    for key, fact in previous.items():
        if (
            not fact.is_current or key in values or not fact.code or fact.value.get("derived")
            or fact.value.get("source_method") != "rules"
        ):
            continue
        for src in fact.sources:
            index[fact.fact_type, fact.code, src.fragment_id].add(key)
    replacements = defaultdict(list)
    for key, item in values.items():
        if key in previous or item.get("derived") or item.get("source_method") != "rules":
            continue
        sources = list(evidence_map[key].values())
        possible = set()
        for src in sources:
            for old in index[item["fact_type"], item.get("code"), src.fragment_id]:
                prior = previous[old]
                if prior.value.get("author") != item["author"]:
                    continue
                if not any(nested_quotes(src, s) for s in prior.sources):
                    continue
                # Не переносим решение с одного замера на другой и не склеиваем
                # два факта, у которых совпал только заголовок выписки.
                if item["fact_type"] == "measurement" and any(
                    prior.value.get(k) != item.get(k) for k in ("amount", "unit", "measurement_position")
                ):
                    continue
                if prior.value.get("date") and item.get("date") and prior.value["date"] != item["date"]:
                    continue
                if not all(any(nested_quotes(s, q) for q in sources) for s in prior.sources):
                    continue
                if not all(any(nested_quotes(s, q) for q in prior.sources) for s in sources):
                    continue
                possible.add(old)
        if len(possible) == 1:
            replacements[possible.pop()].append(key)
    for old, keys in replacements.items():
        if len(keys) != 1:
            continue
        key = keys[0]
        item = values.pop(key)
        prior = previous[old]
        item.setdefault("review_reason", "meaning")
        item.setdefault("subject", "patient")
        if item.get("negated", False) != prior.negated:
            item.setdefault("quality_issue", "denial")
        values[old] = item
        evidence_map[old] = evidence_map.pop(key)


def _collect(doc, candidates, values, evidence_map, report):
    for item in candidates:
        sources = evidence(doc, item)
        if not sources:
            report["rejected"] += 1
            continue
        repeat_key = item.pop("_repeat_key", None)
        value = {
            k: v
            for k, v in item.items()
            if k not in {"start", "end", "evidence", "fragment_id", "ecg_block", "ambiguous_pair", "_outcome"}
        }
        value.setdefault("source_method", "rules")
        value.setdefault("negated", False)
        value.setdefault("uncertain", False)
        value["known_at"] = doc.doc_date.isoformat() if doc.doc_date else None
        key = repeat_key or fact_key(value, doc.logical_key)
        existing = values.setdefault(key, value)
        if (
            existing is not value and value["fact_type"] == "symptom" and doc.doc_type == "interview_transcript"
            and any(old.fragment_id == new.fragment_id and term_key(old.quote) != term_key(new.quote)
                    for old in evidence_map[key].values() for new in sources)
        ):
            existing.setdefault("review_reason", "meaning")
            existing.setdefault("quality_issue", "incomplete")
            existing.setdefault("subject", "patient")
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
        key = candidate.get("_repeat_key") or fact_key(candidate, doc.logical_key)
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
        or "event_position" in candidate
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
        if prior and prior.is_current:
            # Уточнение принадлежности единственной цитаты продолжает её историю.
            # Из нескольких упоминаний отделяем спорное, не меняя остальные.
            anchors = {
                source_key(s) for s in evidence(doc, candidate) if s.quote_start <= position < s.quote_end
            }
            if (prior.confirmation_status != "unconfirmed" or len(prior.sources) == 1) and anchors.intersection(
                source_key(s) for s in prior.sources
            ):
                return key
        candidate["subject_position"] = position
        return separate
    return key


def _completed_revision(doc, previous):
    """Смена несвязанных понятий не отменяет уже оплаченные части документа."""
    fragments = {part.id for part in doc.fragments}
    codes = {
        (fact.fact_type, fact.code)
        for fact in previous.values()
        if fact.is_current and fact.code and fact.value.get("source_method") == "model"
        and any(s.fragment_id in fragments and s.quote_start < doc.model_cursor for s in fact.sources)
    }
    return relevant_revision(doc.text[:doc.model_cursor], codes)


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
    reviewed = set(session.scalars(
        select(Fact.id).join(IngestionRun, Fact.ingestion_run_id == IngestionRun.id).where(
            Fact.patient_id == patient.id, Fact.is_current.is_(True),
            Fact.confirmation_status == "unconfirmed", IngestionRun.kind == "extraction_review",
        )
    ))
    paused = []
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
                if doc.model_cursor and doc.model_catalog not in (revision, _completed_revision(doc, previous)):
                    # Не тратим бюджет на повтор с начала без явного выбора врача.
                    raise GatewayError("catalog_changed")
                from_model, rejected = model_candidates(doc, gateway, candidates)
            except GatewayError as exc:
                if isinstance(exc, InterruptedExtraction):
                    doc.model_cursor = exc.cursor
                    doc.model_catalog = None
                    if exc.cursor:
                        paused.append(doc)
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
        _bind_repeats(doc, candidates, previous)
        for candidate in candidates:
            prior = previous.get(candidate.get("_repeat_key") or fact_key(candidate, doc.logical_key))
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
                    and not (k == "quality_issue" and prior.value[k] == "not_repeated")
                    and (k != "alias_candidate" or (
                        not candidate.get("code") and candidate.get("subject", "patient") == "patient"
                        and candidate.get("review_reason") != "subject"
                    ))
                }
                # Прежние цитаты сверяются в reconcile после сбора всех новых
                # утверждений. Здесь они могли затереть разделение на два события.
                candidate.update(retained)
                if (
                    prior.id in reviewed and prior.value.get("subject") == "patient"
                    and candidate.get("review_reason") == "subject" and not candidate.get("model_subject")
                    and candidate.get("source_method", "rules") == "rules"
                ):
                    # Локальная ссылка на предыдущую реплику не должна вытеснять
                    # уже уточнённую принадлежность. Новые высказывания сохраняем.
                    assertion_spans = [
                        span for span in (candidate.get("evidence") or [
                            {"start": candidate["start"], "end": candidate["end"]}
                        ]) if span["end"] > candidate["start"]
                    ]
                    if assertion_spans and {source_key(src) for src in evidence(doc, {"evidence": assertion_spans})} == {
                        source_key(src) for src in prior.sources
                    }:
                        candidate["evidence"] = assertion_spans
                        candidate.update(subject="patient", review_reason="meaning")
        measurements = _measurements_with_decisions(doc, candidates, previous, restored, restored_sources)
        candidates.extend(derive_bmi(measurements))
        for calculation in derive_qtc(measurements):
            candidates.append({**calculation, "measurement_position": calculation["start"]})
        _collect(doc, candidates, values, evidence_map, report)
    if gateway:
        report["model_calls"] = gateway.calls
        report["review_incomplete"] = sum(bool(call.get("review_incomplete")) for call in gateway.calls)
        report["masked_parts"] = sum(bool(call.get("masked")) for call in gateway.calls)
    _keep_reviewed_proposals(session, patient, values, evidence_map, previous, reviewed)
    _bind_rule_revisions(values, evidence_map, previous)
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
    if paused:
        session.flush()
        current = latest_facts(session, patient)
        for doc in paused:
            doc.model_catalog = _completed_revision(doc, current)
    run.report = report
    run.status = "partial" if report["failed_documents"] else "done"
    run.finished_at = datetime.now(UTC)
    session.flush()
    return report


def _merge_checked(session, doc, previous, candidates, items, report):
    mergeable = []
    ids = collect_hints(session, doc, items, previous, focused=False, mergeable=mergeable)
    if ids:
        report["hints"] = report.get("hints", 0) + len(ids)
    proposals = []
    for item, patient_selected in mergeable:
        prior = related(doc, item, previous)
        if prior and prior.confirmation_status != "unconfirmed":
            continue
        if not patient_selected:
            proposals.append(item)
        elif prior and prior.value.get("requested_review") and prior.value.get("subject_position") == item["start"]:
            # Врач уже отнёс эту фразу к пациенту. В том числе повтор контекста
            # без локального совпадения подтверждает наличие исходной цитаты.
            value = {**prior.value, "start": item["start"], "end": item["end"]}
            if value.get("quality_issue") == "not_repeated":
                value.pop("quality_issue")
                if issue := value.pop("previous_quality_issue", None):
                    value["quality_issue"] = issue
            if context := item.get("_subject_evidence"):
                _add_span(value, context)
            candidates.append(value)
    merge_proposals(candidates, proposals)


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
