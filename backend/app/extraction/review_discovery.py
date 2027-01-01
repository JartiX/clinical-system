"""Дополнительные дословные сведения из независимо проверенного окна."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..model_gateway import GatewayError
from ..model_privacy import require_safe_text
from ..morphology import analyzer
from .language import (
    CLINICAL_TYPES,
    has_predicate,
    person_cases,
    reported_author,
    speaker,
    subject_of,
)
from .measurements import invalid_observation
from .model_evidence import Evidence, validate_hit
from .quote_alignment import EvidenceWindow
from .reading_evidence import qualitative_result, reading_from_quote
from .review_changes import Action, Author, Intent, Subject
from .term_matching import _fold, _matches, normalize_candidate


class Missing(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    missing: Literal["observation", "symptom", "event", "medication", "measurement"]
    quote: str | None = Field(default=None, min_length=3, max_length=1400)
    ref: int | None = Field(default=None, ge=1)
    end_ref: int | None = Field(default=None, ge=1)
    subject: Subject
    author: Author
    label: str | None = Field(default=None, min_length=2, max_length=250)
    negated: bool = False
    uncertain: bool = False
    action: Action | None = None
    basis: str | None = Field(default=None, min_length=2, max_length=250)
    intake_period: Literal["past", "current"] | None = None
    intent: Intent | None = None
    dose: str | None = Field(default=None, min_length=1, max_length=128)
    frequency: str | None = Field(default=None, min_length=1, max_length=128)
    amount: float | None = Field(default=None, allow_inf_nan=False)
    unit: str | None = Field(default=None, min_length=1, max_length=64)


def _separate_result(proof: Evidence, anchor: int, existing):
    """Из двух выводов отделяем первый только при самостоятельной второй части."""
    for boundary in re.finditer(r",\s+(?:и|а|но)\s+", proof.quote, re.IGNORECASE):
        end = proof.start + boundary.start()
        if end <= anchor:
            continue
        before, after = proof.quote[:boundary.start()], proof.quote[boundary.end():]
        if not has_predicate(_fold(before)) or not (
            has_predicate(_fold(after)) or re.search(r"\s[–—-]\s", after)
        ):
            continue
        if any(row["start"] >= end and row["fact_type"] in {"symptom", "measurement"}
               for row in proof.context(existing)):
            return Evidence(proof.source, proof.start, end)
    return proof


def _ambiguous_result(proof: Evidence, phrase: str) -> bool:
    """Словарь может пометить объект исследования как одушевлённый. Оставляем проверку субъекта."""
    prefix = proof.source.text[max(proof.source.window.start, proof.start - 32):proof.start]
    if not re.search(r"■[^()\n]{0,12}\)\s*[:–—-]\s*$", prefix):
        return False
    words = re.findall(r"\b[а-я]+\b", phrase)
    if len(words) < 4 or words[-2] != "не" or any(person_cases(w) for w in words[1:]):
        return False
    noun, result = (analyzer().parse(w)[0].tag for w in (words[0], words[-1]))
    return (
        noun.POS == "NOUN" and noun.case == "nomn" and noun.number == "plur"
        and result.POS == "PRTS" and result.number == noun.number and result.voice == "pssv"
        and any(analyzer().parse(w)[0].tag.case == "gent" for w in words[1:-2])
    )


def _observation(proof: Evidence, doc, point: Missing, existing, text: str):
    """Фраза осмотра остаётся единым результатом. Выделять отрицание из неё нельзя."""
    if point.label and point.label != proof.quote:
        return None
    anchor = proof.start
    try:
        proof = Evidence(proof.source, *proof.source.paragraph(proof.start, proof.end))
        proof = _separate_result(proof, anchor, existing)
    except ValueError:
        # Самостоятельный вывод может быть первым полем перед отдельным числом
        # той же строки. Проверим полную границу, прежде чем оставить его отдельно.
        next_reading = min(
            (row for row in existing if row["fact_type"] == "measurement" and row.get("amount") is not None
             and proof.end <= row["start"] < proof.source.window.end),
            key=lambda row: row["start"], default=None,
        )
        if (
            not next_reading or not has_predicate(_fold(proof.quote))
            or proof.source.text[proof.end:next_reading["start"]].strip(" ,;")
            or proof.source.paragraph(proof.start, next_reading["end"])[0] != proof.start
        ):
            raise
    quote = proof.quote
    window = proof.source.window
    if quote != text[proof.start - window.start:proof.end - window.start] or proof.end <= window.cursor:
        return None
    if (
        doc.doc_type not in CLINICAL_TYPES or point.author != "clinician" or point.subject != "patient"
        or point.negated or point.uncertain or point.dose or point.intent or point.action
        or point.amount is not None or point.unit or point.frequency or len(quote) > 250 or len(quote.split()) < 2
        or re.search(r"[■?!@]|\d{4}", quote) or proof.source.disputed(proof.start, proof.end)
    ):
        return None
    patient = getattr(doc, "patient", None)
    require_safe_text(
        quote, patient_code=getattr(patient, "code", None),
        aliases=getattr(patient, "aliases", ()) or (),
    )
    phrase = _fold(quote)
    subject = subject_of(phrase, "clinician")
    if (
        invalid_observation(phrase) or reported_author(phrase, speaker(phrase)[0]) not in {None, "clinician"}
        or subject != "patient" and not (subject == "unclear" and _ambiguous_result(proof, phrase))
        or any(t.term.fact_type in {"diagnosis", "medication"} for t in _matches(phrase))
        or any(row["fact_type"] in {"symptom", "measurement"} for row in proof.context(existing))
    ):
        return None
    literal = quote.strip(" .;")
    label = " ".join(literal.split())
    reading = reading_from_quote(quote)
    if not reading and (len(label) < 3 or not qualitative_result(phrase)):
        return None
    value = reading or {
        "fact_type": "measurement", "qualitative": True, "code": None, "label": label,
        "term_literal": literal, "term_position": quote.index(literal),
    }
    return {
        **value, "author": "clinician", "negated": False, "uncertain": False, "subject": subject,
        "precision": "unknown", "source_method": "model", "term_position": proof.start + value["term_position"],
        "start": proof.start, "end": proof.end, "review_reason": "meaning" if subject == "patient" else "subject",
    }


def recover(point: Missing, doc, window, text, candidates, blocked, ambiguous, statements, discovery):
    """Предложения из сверки проходят ту же проверку, что и при первом извлечении."""
    source = EvidenceWindow(doc.text, window, blocked, ambiguous)
    try:
        if point.end_ref is not None and (point.missing != "observation" or point.ref is None):
            return None
        if point.ref is not None:
            last = point.end_ref or point.ref
            if not point.ref <= last <= len(statements):
                return None
            offset = statements[point.ref - 1][0]
            final, body = statements[last - 1]
            start = window.start + offset
            end = window.start + final + len(body)
            if not source.visible(start, end) or (point.quote and point.quote.strip() != doc.text[start:end]):
                return None
            proof = Evidence(source, start, end)
        elif point.quote:
            proof = Evidence(source, *source.locate(point.quote))
        else:
            return None
        if proof.end <= window.cursor or proof.quote != text[proof.start-window.start:proof.end-window.start]:
            return None
        existing = proof.context(candidates)
        if point.missing == "observation":
            return _observation(proof, doc, point, candidates, text)
        if not point.label or point.label not in proof.quote:
            return None
        # У пропущенного факта действие сверяется со всей цитатой и её рубрикой.
        # Короткая опора из ответа не заменяет ни один из этих источников.
        attrs = point.model_dump(exclude={"missing", "quote", "ref", "end_ref", "basis"}, exclude_none=True)
        attrs["negation_scope"] = "denied" if point.negated else "affirmed"
        code, _ = normalize_candidate(point.missing, point.label)
        if not code:
            attrs["new_term"] = point.label
        if any(
            row["fact_type"] == point.missing
            and ((code and row.get("code") == code) or _fold(row["label"]) == _fold(point.label))
            for row in existing
        ):
            return None
        try:
            return validate_hit(doc, source, point.missing, proof.quote, attrs, candidates, located=proof)
        except (ValueError, TypeError):
            if discovery:
                discovery.consider(source, point.missing, proof.quote, attrs, located=proof)
            return None
    except (ValueError, TypeError, GatewayError):
        return None
