"""Факты одной фразы, проверка их оснований и сохранение повторных измерений."""

import re
from collections import defaultdict
from datetime import date

from .catalog import Term
from .catalog import terms as _terms
from .clause_context import resolve_context
from .dosage import _DOSE_RE
from .event_dates import _date_fields
from .event_intent import (
    _event_fields,
    condition_start,
    conditional_instruction,
    past_condition,
)
from .language import conditional_event, has_predicate, language, reported_author
from .measurement_values import _measurement_fields, reading_context, repeat_context
from .medication_actions import (
    _actions,
    _medication_fields,
    entry_bounds,
)
from .negation import _negated, _negation
from .regimen_lines import _literal_regimen_entries
from .series import split_series
from .term_matching import Match, _matches, _needs_review


def _conditional(clause, hit, scope):
    """Выделить основание инструкции отдельно от действия и его срока."""
    before, after = clause[:hit.start], clause[hit.end:]
    start = condition_start(before, clause[hit.start:hit.end])
    if start is None:
        return None
    prefix = before[:start]
    trailing = after.split(",", 1)[0]
    # Сказуемое в изъявительном наклонении может описывать уже состоявшийся приём.
    directive = conditional_event(before, after) or conditional_instruction(after)
    planned = scope.intent == "prescription" or any(
        a.intent == "prescription" and (
            a.end <= start and "," not in prefix[a.end:] or hit.end <= a.start <= hit.end + len(trailing)
        )
        for a in scope.actions
    )
    possible = before.startswith(("если ", "в случае "), start)
    if possible and "," in after:
        directive |= conditional_instruction(after.split(",", 1)[1])
    regimen = bool(_DOSE_RE.search(prefix) or re.match(r"^[авпс]/[вкм]\b", prefix))
    if not (planned or directive or possible) and any(
        a.intent == "actual" and a.end <= start and "," not in prefix[a.end:] for a in scope.actions
    ):
        return None
    if not (directive or planned or possible or regimen):
        return None
    explicit = directive or planned or (regimen and not has_predicate(prefix) and not has_predicate(trailing))
    return start, explicit and not past_condition(before[start:])


def _review_fields(fields, clause, hit, hits, index, start, author, uncertain, negated, check_denial):
    term = hit.term
    literal = clause[hit.start : hit.end]
    if term.code == "consultation" or (
        term.fact_type == "event" and not fields.get("intent") and not negated
        and (author != "clinician" or uncertain or re.search(r"\bна\s+$", clause[:hit.start]))
    ):
        fields.setdefault("review_reason", "meaning")
        fields.setdefault("quality_issue", "action")
    if check_denial and term.fact_type not in {"symptom", "medication"}:
        fields.update(review_reason="meaning", quality_issue="denial")
    if term.fact_type == "symptom":
        fields["_literal_span"] = (start + hit.start, start + hit.end)
        if check_denial or negated and any(
            other.term.code == term.code and not _negated(clause, hits, i)
            for i, other in enumerate(hits) if i != index
        ):
            fields.update(review_reason="meaning", quality_issue="denial")
    if literal and _needs_review(hit, clause):
        fields.update(
            review_reason="meaning",
            dictionary_match=True,
            term_literal=literal,
            term_position=start + hit.start,
        )


def _append_fact(facts: list[dict], base: dict, fields: dict):
    paired = next((name for name in ("diastolic", "qtc") if name in fields), None)
    second = fields.pop(paired) if paired else None
    facts.append({**base, **fields})
    if paired:
        target = next(t for t in _terms() if t.calculation == paired)
        facts.append({**facts[-1], "code": target.code, "label": target.label, "amount": second})


def _literal_medications(clause: str, hits: list[Match]) -> list[Match]:
    """Дословная позиция добавляется лишь там, где ни одна статья словаря её не покрыла."""
    if not _DOSE_RE.search(clause):
        return []
    meds = [hit for hit in hits if hit.term.fact_type == "medication"]
    return [
        Match(Term("medication", None, clause[left:right]), left, right)
        for left, right in _literal_regimen_entries(clause, _actions(clause, meds))
        if not any(hit.start < right and left < hit.end for hit in hits)
    ]


class _Measurements:
    """Общая привязка замеров одной фразы, включая парные и повторные значения."""

    def __init__(self, clause, start, times, hits):
        self.clause = clause
        self.start = start
        self.times = times
        self.seen = set()
        self.repeats = defaultdict(list)
        for position, left, right in split_series(clause, hits):
            self.repeats[position].append((left, right))

    def record(self, facts, base, fields, hit, limit):
        term = hit.term
        negated = fields["negated"]
        uncertain = base["uncertain"]
        # Первый замер сохраняет прежний ключ. Повтор различаем по месту, дате и полярности.
        if term.calculation == "ecg" and term.code in self.seen and any(
            f["code"] == term.code and f["negated"] == negated and f.get("date") == base.get("date") for f in facts
        ):
            return
        timing, historical = reading_context(self.clause, hit, limit)
        if timing:
            fields["measurement_context"] = timing
        if timing or fields.get("specimen") or fields.get("result_status") == "pending":
            fields["measurement_position"] = self.start + hit.start
        if historical and base.get("date_origin") == "document":
            base.update(date=None, precision="unknown", date_origin="unknown")
        if term.calculation in {"respiratory_rate", "oxygen_saturation"} and not timing and not fields.get("evidence"):
            # У точного числового поля есть собственная цитата в составном осмотре.
            base["start"] = self.start + hit.start
            base["end"] = self.start + limit
        if term.code in self.seen:
            base["measurement_position"] = self.start + hit.start
            if not timing:
                fields["evidence"] = [{"start": self.start + hit.start, "end": self.start + limit}]
        count = len(facts)
        _append_fact(facts, base, fields)
        self.seen.update(item["code"] for item in facts[count:])
        if (
            not self.repeats.get(hit.start)
            or negated
            or uncertain
            or "amount" not in fields
        ):
            return
        for left, right in self.repeats[hit.start]:
            # Повтор наследует название и контекст. Число и единицу разбираем заново.
            if any(t.start < right and t.end > left for t in self.times):
                continue
            piece = self.clause[hit.start : hit.end] + self.clause[left:right]
            label = Match(term, 0, hit.end - hit.start)
            extra = _measurement_fields(piece, label, False, [], len(piece))
            if not extra or "amount" not in extra:
                continue
            span = {"start": self.start + left, "end": self.start + right}
            extra.update(
                **span,
                negated=False,
                measurement_position=span["start"],
                evidence=[{"start": self.start, "end": self.start + hit.end}, span],
            )
            extra_base = base
            if relative := repeat_context(self.clause, left):
                extra["measurement_context"] = " ".join(relative[0].split())
                extra["evidence"][-1] = {**span, "start": self.start + relative.start()}
                if relative["history"] and base.get("date_origin") == "document":
                    extra_base = {**base, "date": None, "precision": "unknown", "date_origin": "unknown"}
            if fields.get("dictionary_match"):
                extra.update(dictionary_match=True, review_reason="meaning")
            _append_fact(facts, extra_base, extra)


def read_clause(
    clause: str,
    start: int,
    end: int,
    anchor: date | None,
    author: str,
    context: str | None,
    previous: list[dict],
    *,
    doc_type: str | None = None,
) -> list[dict]:
    rules = language()
    author = reported_author(clause, author)
    if clause.endswith("?") and not rules["diagnosis_heading"].search(clause):
        return []
    hits = _matches(clause)
    literal_meds = _literal_medications(clause, hits)
    if literal_meds:
        hits = sorted([*hits, *literal_meds], key=lambda hit: hit.start)
    scope = resolve_context(clause, hits, previous, author, anchor, context)
    context, times = scope.intent, scope.times
    measurements = _Measurements(clause, start, times, hits)
    facts = []
    continued = scope.meds if scope.continuation else []
    for index, hit in enumerate(hits + continued):
        term = hit.term
        negated, check_denial = _negation(clause, hits, index) if index < len(hits) else (False, False)
        uncertain = bool(rules["uncertainty"].search(clause) or re.search(r"\bможет быть\b", clause) or clause.endswith("?"))
        fields = {"negated": negated}
        action = None
        condition = None
        context_source = scope.continuation if index >= len(hits) else scope.date_source
        quote_start = context_source["start"] if context_source else start
        right = hits[index + 1].start if index + 1 < len(hits) else len(clause)
        if term.fact_type == "medication":
            if rules["allergy_context"].search(clause[: hit.start]):
                continue
            fields, action = _medication_fields(clause, hit, scope.meds, scope.actions, author, negated, context, times)
            if hit in literal_meds:
                fields.update(term_candidate=term.label, term_position=start + hit.start)
                fields.setdefault("review_reason", "meaning")
            if literal_meds:
                right = entry_bounds(clause, hit, scope.meds, scope.actions)[1]
                limit = hit.end + len(clause[hit.end:right].rstrip(" \t,;"))
                own = {"start": start + hit.start, "end": start + limit}
                fields.update(own)
                fields["evidence"] = (
                    [{"start": start + action.start, "end": start + action.end}, own]
                    if action and action.end <= hit.start else [own]
                )
        elif term.fact_type == "measurement":
            if context == "prescription" and term.calculation not in {None, "height", "weight", "bmi"}:
                continue
            value = _measurement_fields(clause, hit, negated, times, right)
            if value is None:
                continue
            fields.update(value)
            if uncertain and "reference_status" in fields:
                fields["reference_status"] = "unknown"
        elif term.fact_type in {"symptom", "event"} and (condition := _conditional(clause, hit, scope)):
            uncertain = True
            fields.update(review_reason="meaning", quality_issue="condition")
            if term.fact_type == "event":
                fields["intent"] = "mention"
            if condition[1] and not (check_denial or negated):
                fields["review_advice"] = "condition"
        elif term.fact_type == "event":
            details = _event_fields(
                clause, hit, context, scope.actions, author, times, negated, check_denial, facts, quote_start, end,
                doc_type=doc_type,
            )
            if details is None:
                continue
            fields.update(details)
        _review_fields(fields, clause, hit, hits, index, start, author, uncertain, negated, check_denial)
        if quote_start < start:
            fields["evidence"] = [
                {"start": quote_start, "end": context_source["end"]},
                {"start": start, "end": end},
            ]
        local_times = times
        if condition:
            # Условие не наследует дату инструкции или заголовка.
            local_times = [
                t for t in times if condition[0] <= t.start and (
                    t.end <= hit.start or t.start >= hit.end and not clause[hit.end:t.start].strip()
                )
            ]
        base = {
            "fact_type": term.fact_type,
            "code": term.code,
            "label": term.label,
            "start": quote_start,
            "end": end,
            "author": author,
            "uncertain": uncertain,
            **_date_fields(
                clause, local_times, anchor, hit, action,
                fields.get("intake_period") == "past" or bool(rules["history"].search(clause))
                or bool(condition) or (term.fact_type == "event" and fields.get("intent") == "mention"),
            ),
        }
        if term.fact_type == "measurement":
            measurements.record(facts, base, fields, hit, right)
        else:
            _append_fact(facts, base, fields)
    return facts
