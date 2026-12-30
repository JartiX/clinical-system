"""Сохранение оснований, внесённых уточнений и решений на следующем разборе."""

from collections import defaultdict

from sqlalchemy import select

from ..facts.evidence import evidence, fact_key, nested_quotes, source_key
from ..models import Fact


def keep_reviewed_proposals(session, patient, values, evidence_map, previous, reviewed):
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


def bind_rule_revisions(values, evidence_map, previous):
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


def preserve_context(doc, candidates, previous, reviewed):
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
