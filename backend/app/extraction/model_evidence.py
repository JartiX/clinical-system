"""Проверка одной модельной записи и её привязки к полному высказыванию."""

import re
from dataclasses import dataclass

from ..facts.schema import Fields
from .attribute_alignment import align_fields
from .language import (
    boundaries,
    conditional_event,
    needs_antecedent,
    reported_author,
    speaker,
    subject_of,
    third_party_reference,
)
from .language import language as _language
from .measurements import invalid_observation
from .model_attributes import validate_attributes
from .model_context import check_scope, has_negation, resolve_assertion
from .prescription_context import prescription_basis
from .quote_alignment import EvidenceWindow
from .reporting import asserted_author
from .subject_context import (
    adjacent_subject,
    complaint_subject,
    patient_subject_supported,
    subject_evidence,
)
from .term_matching import _fold
from .windows import Window


def _conditional_advice(text: str) -> bool:
    """Для рекомендации проверить всю фразу, даже если модель выделила только следствие."""
    return any(conditional_event(match[0], text[match.end() :]) for match in re.finditer(r"\bпри\s+", text))


def _turn_author(text: str, start: int, window: Window, blocked_spans: list) -> str | None:
    """Проверить автора продолжения той же реплики без перехода на другую строку."""
    left = text.rfind("\n", 0, start) + 1
    if left < window.start or any(a < start and b > left for a, b in blocked_spans):
        return None
    role, body = speaker(_fold(text[left:start]))
    if ":" in body or reported_author(body):
        return None
    return role


def _check_context(text: str, start: int, end: int, fields: Fields):
    """Учесть явно указанного говорящего и другого субъекта слева от обрезанной цитаты."""
    rules = _language()
    left = max(text.rfind(delimiter, 0, start) for delimiter in "\n.!?;") + 1
    phrase = _fold(text[left:end])
    target = phrase
    for boundary in boundaries(phrase):
        if boundary.end() <= start - left and rules["new_subject"].match(phrase[boundary.end() :]):
            target = phrase[boundary.end() :]
    subject = subject_of(target, fields.author)
    if subject == "patient" and needs_antecedent(speaker(target)[1].strip(), fields.author):
        subject = "unclear"
    boundary = re.compile(r"[\n.!?;]").search(text, end - 1)
    if boundary and boundary[0] == "?":
        raise ValueError()
    tail = _fold(text[end : boundary.start() if boundary else None])
    if fields.fact_type in {"symptom", "event"} and _conditional_advice(phrase + tail):
        raise ValueError()
    if not fields.uncertain and rules["uncertainty"].search(target + tail):
        raise ValueError()
    role, _ = speaker(phrase)
    author = reported_author(phrase, role)
    if author and fields.author != author:
        raise ValueError()
    return subject


@dataclass(frozen=True)
class Evidence:
    """Указатели на фрагмент первоисточника, разрешённый для текущего запроса."""

    source: EvidenceWindow
    start: int
    end: int

    @property
    def quote(self):
        return self.source.text[self.start:self.end]

    def context(self, candidates):
        return [
            item for item in candidates
            if item["start"] < self.end and self.start < item["end"] and not item.get("derived")
        ]

    def check_origin(self, doc, fields, link):
        if fields.fact_type == "measurement":
            left = doc.text.rfind("\n", 0, self.start) + 1
            right = doc.text.find("\n", self.end)
            if invalid_observation(_fold(doc.text[left:right if right >= 0 else None])):
                raise ValueError()
        if doc.doc_type in {"informant_interview", "informant_record"} and fields.author == "patient":
            raise ValueError()
        return "patient" if link else _check_context(doc.text, self.start, self.end, fields)

    def complete(self, fields, scope, literal):
        left, right = self.source.statement(self.start, self.end)
        _, prefix = speaker(_fold(self.source.text[left:self.start]))
        tail = self.source.text[self.end:right]
        if not (prefix.strip(" —–-\t") or tail.strip(" .\t\r")):
            return self
        # Прежний формат возвращал короткую цитату для условных фраз.
        surrounding = self.source.text[left:right]
        if not (
            scope is None and literal is None and fields.uncertain
            and fields.fact_type in ("symptom", "event")
            and _language()["uncertainty"].search(_fold(surrounding))
            and not has_negation(surrounding)
            and not third_party_reference(_fold(surrounding))
        ):
            raise ValueError()
        return Evidence(self.source, left, right)

    def verify_speaker(self, fields, subject):
        left = max(self.source.text.rfind(c, 0, self.start) for c in "\n.!?;") + 1
        full = _fold(self.source.text[left:self.end])
        if reported_author(full, speaker(full)[0]):
            return
        role = _turn_author(self.source.text, self.start, self.source.window, self.source.blocked)
        if role and role != fields.author:
            raise ValueError()
        if fields.author != "patient" and not (
            role == "informant" and subject == "unclear" and fields.fact_type in {"symptom", "event"}
        ):
            raise ValueError()

    def preceding(self, prior, link, author, local):
        if prior is None:
            span = (
                adjacent_subject(self.source.text, self.start, self.quote, author)
                if not link and local != "other" else None
            )
        else:
            body = _fold(self.quote)
            if link or _language()["first_person"].search(body) or _language()["new_subject"].match(body):
                raise ValueError()
            span = subject_evidence(self.source.text, self.start, prior)
            if not (third_party_reference(_fold(prior)) or needs_antecedent(body, author)):
                raise ValueError()
        if span and not self.source.visible(span["start"], span["end"]):
            raise ValueError()
        return span

    def attribute_subject(self, doc, value, subject, local, literal, span):
        if span:
            local = "unclear"
            value["_subject_evidence"] = span
        if literal is not None and subject == "other" and local != "other" and not span:
            raise ValueError()
        if local == "unclear" or subject != "patient":
            value.update(start=self.start, end=self.end, model_subject=subject)
            if subject == "patient" and patient_subject_supported(doc, value):
                value.update(subject="patient", review_reason="meaning")
            else:
                value.update(subject="other" if subject == "other" else "unclear", review_reason="subject")
                value.pop("alias_candidate", None)


def validate_hit(doc, source: EvidenceWindow, kind: str, phrase: str, attributes: dict, candidates, *, located=None):
    attrs = dict(attributes or {})
    anchor = attrs.pop("quote_anchor", None)
    proof = located or Evidence(source, *source.locate(phrase, anchor))
    if proof.end <= source.window.cursor:
        return None
    subject = attrs.pop("subject", None)
    preceding = attrs.pop("subject_context", None)
    assertion = attrs.pop("assertion", None)
    frequency = attrs.pop("frequency", None)
    novel = attrs.pop("new_term", None)
    alias = attrs.pop("alias_candidate", None)
    literal = novel if novel is not None else alias
    action_evidence = attrs.pop("action_evidence", None)
    scope = attrs.pop("negation_scope", None)
    issue = attrs.pop("quality_issue", None)
    if subject not in ("patient", "other", "unclear") or (
        literal is not None and (not isinstance(literal, str) or not literal.strip())
    ):
        raise ValueError()
    precision = attrs.pop("precision", "day" if attrs.get("date") else "unknown")
    if isinstance(attrs.get("amount"), bool) or "fact_type" in attrs:
        raise ValueError()
    context = proof.context(candidates)
    if kind == "medication" and attrs.get("intake_period") and attrs.get("action") in {"taking", "not_taking"}:
        attrs.setdefault("intent", "actual")
    attrs = align_fields(attrs, kind, proof.quote, context)
    fields = Fields.model_validate({**attrs, "fact_type": kind})
    check_scope(scope, fields, frequency)
    link = resolve_assertion(doc, proof.start, proof.end, assertion, fields, scope, literal)
    local = proof.check_origin(doc, fields, link)
    prescribed = prescription_basis(doc, proof, fields) if kind == "medication" and not link and local == "patient" else None
    value = validate_attributes(
        fields, proof.quote, precision, doc.doc_date, context, link,
        frequency, novel, alias, scope, action_evidence, prescribed=bool(prescribed),
    )
    if prescribed:
        for key in ("evidence", "duration_text", "duration_days"):
            if key in prescribed:
                value.setdefault(key, prescribed[key])
    if kind == "event" and fields.intent in {"prescription", "mention"}:
        value.setdefault("quality_issue", "action")
    same_local = any(
        item["fact_type"] == kind and item.get("code") == value.get("code")
        for item in context
    )
    if (literal or scope or action_evidence or anchor or not same_local) and not link:
        proof = proof.complete(fields, scope, literal)
        if scope is None and not fields.negated and has_negation(proof.quote):
            raise ValueError()
        if not same_local and literal is None and scope == "affirmed" and has_negation(proof.quote):
            raise ValueError()
        if literal and doc.doc_type == "interview_transcript":
            proof.verify_speaker(fields, subject)
        if needs_antecedent(_fold(proof.quote), fields.author):
            local = "unclear"
    if literal is not None:
        token = value.get("term_candidate") or value["term_literal"]
        value["term_position"] = proof.start + proof.quote.index(token)
    value.update(start=proof.start, end=proof.end, source_method="model")
    if not link and not preceding and local in {"other", "unclear"}:
        owner = complaint_subject(doc.text, doc.doc_type, value)
        if owner is not None:
            local = owner
    if local == "other" and (literal is None or subject != "other"):
        raise ValueError()
    if source.disputed(proof.start, proof.end):
        local = "unclear"
    span = proof.preceding(preceding, link, fields.author, local)
    proof.attribute_subject(doc, value, subject, local, literal, span)
    if (
        not link and not span and value.get("subject", "patient") == "patient"
        and (origin := asserted_author(doc.text, getattr(doc, "doc_type", None), value))
        and origin != value["author"]
    ):
        value.update(author=origin, quality_issue="author")
    value.setdefault("review_reason", "meaning")
    if issue in ("incomplete", "denial", "action", "meaning", "date", "dose", "author", "condition"):
        value["quality_issue"] = issue
    if scope:
        value["negation_scope"] = scope
    return value
