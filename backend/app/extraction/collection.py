"""Сбор проверяемых утверждений по всем основаниям и расчёт зависимых показателей."""

from ..facts.evidence import evidence, fact_key, source_key
from ..facts.reconciliation import matching_decision
from .catalog import term_key
from .measurement_values import derive_bmi, derive_qtc


def collect(doc, candidates, values, evidence_map, report):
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


def add_calculations(doc, candidates, previous, restored, restored_sources):
    measurements = _measurements_with_decisions(doc, candidates, previous, restored, restored_sources)
    candidates.extend(derive_bmi(measurements))
    for calculation in derive_qtc(measurements):
        candidates.append({**calculation, "measurement_position": calculation["start"]})
