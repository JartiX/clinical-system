"""Идентичность утверждения при повторной обработке его источников."""

import json
from collections import defaultdict

from ..facts.evidence import evidence, fact_key, nested_quotes, source_key
from .catalog import term_key
from .intake_period import distinct_periods
from .language import CLINICAL_TYPES, has_predicate
from .measurement_values import observation_codes
from .proposals import add_span
from .subject_context import patient_subject_supported
from .term_matching import normalize_candidate


def review_identity(value):
    """Рекомендация и предлагаемые поля относятся только к поддерживающим их цитатам."""
    changes = {k: v for k, v in (value.get("model_suggestion") or {}).items() if v != value.get(k)}
    return (
        value.get("subject", "patient"), value.get("author"), bool(value.get("negated")),
        value.get("review_advice"), json.dumps(changes, sort_keys=True),
    )


def citation_identity(src):
    """Конечная точка может остаться вне локальной цитаты. Вопросительный знак значим."""
    return src.fragment_id, src.quote_start, src.quote.rstrip(" .!;\t")


def _same_assertion(doc, old, new):
    """Допустимы уточнение дозы и привязка ко дню документа, но не два разных события."""
    if old["fact_type"] != new["fact_type"] or old.get("subject", "patient") != new.get("subject", "patient"):
        return False
    if distinct_periods(old, new):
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
        for field in ("date", "precision", "dose", "term_position", "intake_period"):
            value.pop(field, None)
        if not value.get("code"):
            value["label"] = term_key(value["label"])
            value["code"], _ = normalize_candidate(value["fact_type"], value["label"])
        return fact_key(value, doc.logical_key)

    return comparable(old) == comparable(new)


def bind_repeats(doc, candidates, previous):
    """Переиспользуем цепочку версий только при однозначном совпадении в обе стороны."""
    _separate_events(doc, candidates, previous)
    _bind_reviewed_sources(doc, candidates, previous)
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


def _bind_reviewed_sources(doc, candidates, previous):
    """Восстановить решение по точной цитате до выделения неоднозначного субъекта."""
    fragments = {part.id for part in doc.fragments}
    by_source = defaultdict(list)
    for prior in previous.values():
        if not prior.is_current:
            continue
        if "subject_position" not in prior.value and prior.value.get("model_subject") != "patient":
            continue
        for src in prior.sources:
            if src.fragment_id in fragments:
                by_source[citation_identity(src)].append(prior)
    if not by_source:
        return
    for item in candidates:
        sources = {citation_identity(src) for src in evidence(doc, item)}
        matches = {}
        for anchor in sources:
            for prior in by_source.get(anchor, ()):
                position = prior.value.get("subject_position")
                bound = item if position is None else {**item, "subject_position": position}
                if fact_key(bound, doc.logical_key) == prior.logical_key:
                    matches[prior.logical_key] = prior
        if len(matches) != 1:
            continue
        prior = next(iter(matches.values()))
        if not sources.issubset({citation_identity(s) for s in prior.sources}):
            continue
        if (
            item.get("review_reason") == "subject" and not item.get("model_subject")
            and prior.value.get("subject") == prior.value.get("model_subject") == "patient"
            and prior.value.get("review_reason") == "meaning" and patient_subject_supported(doc, item)
        ):
            item.update(subject="patient", model_subject="patient", review_reason="meaning")
        # Несколько равнозначных цитат могут иметь общий позиционный ключ.
        if "subject_position" in prior.value:
            item["subject_position"] = prior.value["subject_position"]


def _separate_events(doc, candidates, previous):
    """Разные реплики об одном виде события или признаке требуют отдельных оснований."""
    groups = defaultdict(list)
    for item in candidates:
        symptom = item["fact_type"] == "symptom" and doc.doc_type in (
            CLINICAL_TYPES | {"interview_transcript", "informant_interview"}
        )
        if (item["fact_type"] == "event" or symptom) and item.get("code") and "term_position" not in item:
            groups[fact_key(item, doc.logical_key)].append(item)
    for key, group in groups.items():
        if group[0]["fact_type"] == "symptom" and doc.doc_type in CLINICAL_TYPES and (
            len(group) < 2 or sum(
                has_predicate(doc.text[part["start"]:part["end"]].casefold()) for part in group
            ) < 2
        ):
            # Краткие повторные названия в списке остаются общей записью.
            # Самостоятельные высказывания могут описывать разную динамику.
            continue
        prior = previous.get(key)
        by_phrase = {}
        previous_end = None
        last_position = None
        for item in sorted(group, key=lambda it: it["start"]):
            phrase = term_key(doc.text[item["start"]:item["end"]]).rstrip(" .!?")
            if item["fact_type"] == "symptom":
                # Сохраняем ключ первой реплики и ранее принятые совместные решения.
                # Повторы одинаковой формулировки остаются основаниями одной записи.
                position = by_phrase.setdefault(phrase, item["start"])
                if len(by_phrase) > 1 and (not prior or prior.confirmation_status == "unconfirmed"):
                    if position != next(iter(by_phrase.values())):
                        item["subject_position"] = position
                    for candidate in (group[0], item):
                        candidate.setdefault("review_reason", "meaning")
                        candidate.setdefault("quality_issue", "incomplete")
                continue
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


def bind_occurrences(doc, candidates, previous):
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
                        add_span(item, {"start": src.quote_start, "end": src.quote_end})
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
        or "subject_position" in candidate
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
