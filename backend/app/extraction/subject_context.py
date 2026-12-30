"""Проверка принадлежности высказываний и точных границ соседних реплик."""

import re

from .language import (
    ASSERTION_BREAK,
    CLINICAL_TYPES,
    has_dependent_person_form,
    needs_antecedent,
    reported_author,
    speaker,
    subject_of,
    third_party_reference,
)
from .language import language as _language
from .term_matching import _fold, _matches


def adjacent_subject(text: str, start: int, quote: str, author: str) -> dict | None:
    """Вернуть соседнюю фразу о другом лице, когда новая фраза не называет субъекта."""
    if not needs_antecedent(speaker(_fold(quote))[1], author, previous_person=True):
        return None
    base = max(0, start - 500)
    prefix = text[base:start]
    delimiters = list(ASSERTION_BREAK.finditer(_fold(prefix)))
    if not delimiters:
        return None
    last = delimiters[-1]
    if speaker(_fold(prefix[last.end() :]))[1].strip():
        return None
    # Точка и перенос перед одной репликой служат общей границей.
    while len(delimiters) > 1 and not prefix[delimiters[-2].end() : delimiters[-1].start()].strip():
        delimiters.pop()
    end = delimiters[-1].end()
    left = delimiters[-2].end() if len(delimiters) > 1 else 0
    if (base and not left) or re.search(r"\n\s*\n", prefix[end - 1 :]):
        return None
    raw = prefix[left:end]
    if not third_party_reference(speaker(_fold(raw))[1]):
        return None
    return {
        "start": base + left + len(raw) - len(raw.lstrip()),
        "end": base + left + len(raw.rstrip()),
    }


def stale_subject_evidence(text: str, start: int, end: int, item: dict) -> bool:
    """Распознать устаревшую ссылку на мнимого участника в соседней фразе."""
    prior = item.get("_subject_evidence")
    if (
        not prior or item.get("subject") != "unclear" or item.get("author") != "patient"
        or item.get("fact_type") != "symptom"
        or not 0 <= prior["start"] < prior["end"] <= start < end <= len(text)
        or text[prior["end"] : start].strip(" .!?;\r\n\t")
    ):
        return False
    quote = _fold(text[start:end])
    preceding = _fold(text[prior["start"] : prior["end"]])
    return bool(
        re.match(r"^(?:также\s+)?жалобы\s+на\b", quote)
        and subject_of(quote, "patient") == "patient"
        and not third_party_reference(quote)
        and has_dependent_person_form(preceding)
        and not third_party_reference(preceding)
        and subject_of(preceding, "patient") == "patient"
        and not needs_antecedent(preceding, "patient")
    )


def _attributed_clause(phrase: str, item: dict) -> str:
    """Отделить обстоятельство только при однозначной опоре факта в главной части."""
    split = re.search(r",\s*(?:когда|из-за чего|после чего)\b|\s+связан[а-я]*\s+с\s+", phrase)
    if not split:
        return phrase
    if item.get("code"):
        spans = [
            hit.end for hit in _matches(phrase)
            if hit.term.fact_type == item["fact_type"] and hit.term.code == item["code"]
        ]
    else:
        literal = item.get("term_candidate") or item.get("term_literal") or item.get("label")
        if not literal:
            return phrase
        spans = [m.end() for m in re.finditer(r"(?<!\w)" + re.escape(_fold(literal)) + r"(?!\w)", phrase)]
    # Не переносим вывод на вторую жалобу, в том числе повторную с тем же кодом.
    if len(spans) == 1 and spans[0] <= split.start():
        return phrase[:split.start()]
    return phrase


def patient_subject_supported(doc, item: dict) -> bool:
    """Можно ли принять уточнение модели о пациенте для последующей сверки врачом."""
    start, end = item.get("start"), item.get("end")
    author = item.get("author")
    if (
        type(start) is not int or type(end) is not int or not 0 <= start < end <= len(doc.text)
        or item.get("fact_type") not in {"symptom", "event", "medication"}
        or author not in {"patient", "clinician", "informant"}
        or item.get("subject") == "other" or item.get("model_subject") == "other"
        or item.get("quality_issue") == "author" or item.get("subject_position") is not None
        or item.get("_subject_evidence") or item.get("evidence")
    ):
        return False
    # Обрезанная цитата может исключить владельца жалобы слева либо вопрос справа.
    left = max(doc.text.rfind(mark, 0, start) for mark in "\n.!?;") + 1
    right = re.search(r"[.!?;\n]", doc.text[end:])
    limit = end if doc.text[end - 1] in ".!?;" else end + right.end() if right else len(doc.text)
    phrase = _fold(doc.text[left:limit]).strip()
    if not phrase or re.search(r"[?■\n]|\[(?:скрыто|имя)\]", phrase):
        return False
    role, body = speaker(phrase)
    if not role:
        line_start = doc.text.rfind("\n", 0, left) + 1
        role = speaker(_fold(doc.text[line_start:left]))[0]
    source = reported_author(phrase, role)
    if source and source != author:
        return False
    claim = _attributed_clause(phrase, item) if doc.doc_type in CLINICAL_TYPES else phrase
    _, body = speaker(claim)
    if subject_of(claim, author) != "patient" or third_party_reference(body):
        return False
    if re.search(r"\b(?:он[аи]?|у (?:него|нее|них)|ему|ей|им)\b", body):
        return False
    explicit = bool(re.match(r"^(?:у\s+)?пациент\w*\b", body))
    if author == "informant" or doc.doc_type in {"informant_interview", "informant_record"}:
        return explicit and author == "informant"
    if doc.doc_type == "interview_transcript":
        if author != "patient" or not _language()["first_person"].search(body):
            return False
        if re.search(r"\b(?:вы|вас|вам|ваш\w*)\b", body):
            return False
    elif doc.doc_type not in CLINICAL_TYPES:
        return False
    if author == "clinician" and _language()["first_person"].search(body):
        return False
    return adjacent_subject(doc.text, left, phrase, author) is None


def subject_evidence(text: str, start: int, context: str) -> dict:
    """Соседняя фраза может потребовать проверки, но не создаёт самостоятельного факта."""
    if not isinstance(context, str) or not context.strip() or len(context) > 400:
        raise ValueError()
    left = text.rfind(context, 0, start)
    if (
        left < 0
        or text.find(context) != text.rfind(context)
        or (left and text[left - 1].isalnum() and context[0].isalnum())
    ):
        raise ValueError()
    if not any(ch.isalpha() for ch in context) or re.search(r"[.!?;]\s+\S|\n", context.strip()):
        raise ValueError()
    end = left + len(context)
    gap = text[end:start]
    if re.search(r"\n\s*\n", text[left:start]) or not re.fullmatch(r"[\s.!?;:—–-]*", gap):
        raise ValueError()
    if not gap and context[-1].isalnum() and text[start].isalnum():
        raise ValueError()
    return {"start": left, "end": end}
