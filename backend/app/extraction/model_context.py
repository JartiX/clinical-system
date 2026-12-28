"""Проверка связи между темой разговора и следующей репликой в документе."""

import re
from dataclasses import dataclass
from datetime import date

from ..facts.schema import Fields
from .dates import find_time_mentions
from .rules import _DOSE_RE, _actions, _fold, _language, _matches, subject_of

_BREAK = re.compile(r"[!?;]+|(?<!\bтаб)\.(?!\d)|\n+")
_NEGATIVE = re.compile(r"\b(?:нет|не|никогда|отрицаю|отсутству\w*)\b")
_HESITATION = re.compile(r"\b(?:не (?:помню|знаю|уверен\w*)|может быть|вроде|кажется|бы)\b")
_COLLOQUIAL = {
    "stop": re.compile(r"\b(?:забросил[аи]?|бросил[аи]?|перестал[аи]?|прекратил[аи]?|отказал(?:ся|ась|ись))\b"),
    "taking": re.compile(r"\b(?:глотаю|пропиваю|выпиваю|допиваю|сижу на нем|сижу на ней)\b"),
    "change": re.compile(r"\b(?:убавил[аи]?|прибавил[аи]?|сбавил[аи]?|сократил[аи]?)\b"),
}


@dataclass(frozen=True)
class Assertion:
    start: int
    text: str
    narrative_anchor: date | None


def _speaker(text):
    for author, pattern in _language()["speakers"].items():
        if match := pattern.match(text):
            return author, text[match.end() :]
    return None, text


def _check_reply(fields: Fields, topic: str, reply: str, question: bool):
    """Короткое «да» относится только к одному прямому вопросу без отрицания."""
    rules = _language()
    if question and (_NEGATIVE.search(topic) or re.search(r"\b(?:или|либо)\b", topic)):
        raise ValueError()
    if rules["uncertainty"].search(topic) or _HESITATION.search(topic):
        raise ValueError()
    if (rules["uncertainty"].search(reply) or _HESITATION.search(reply)) and not fields.uncertain:
        raise ValueError()
    if re.search(r"\bне (?:помню|знаю|уверен\w*)\b", reply):
        raise ValueError()
    if fields.action == "not_taking":
        fields.negated = True
    negative = bool(_NEGATIVE.search(reply))
    if negative != fields.negated:
        raise ValueError()
    if fields.fact_type == "symptom":
        if not question or not re.search(r"\b(?:да|нет|есть|быва\w*|был\w*|отрицаю|отсутству\w*)\b", reply):
            raise ValueError()
        return
    if fields.fact_type != "medication" or fields.intent not in {None, "actual"}:
        raise ValueError()
    if fields.negated != (fields.action == "not_taking"):
        raise ValueError()
    if re.search(r"\b(?:купил\w*|покупа\w*|забыл\w*|не смог\w*|собира\w*|не стал\w*)\b", reply):
        raise ValueError()
    actions = _actions(reply)
    if actions:
        if any(a.action != fields.action or a.intent == "prescription" for a in actions):
            raise ValueError()
        return
    if (
        question
        and rules["drug_question"].search(topic)
        and all(a.action == "taking" for a in _actions(topic))
        and fields.action in {"taking", "not_taking"}
        and not any(pattern.search(reply) for pattern in _COLLOQUIAL.values())
        and (
            re.match(r"(?:да|нет)\b", reply)
            or (
                not negative and fields.dose and re.match(r"(?:только\s+)?по\s+", reply) and _DOSE_RE.search(reply)
            )
        )
    ):
        return
    # Не путать бытовые действия с препаратом (например, покупку) с его приёмом.
    if not (
        re.search(r"\b(?:его|ее|им|на нем|на ней|эти таблетки|этот препарат|от него|от нее)\b", reply)
        and [key for key, pattern in _COLLOQUIAL.items() if pattern.search(reply)] == [fields.action]
    ):
        raise ValueError()


def resolve_assertion(doc, start: int, end: int, assertion: str | None, fields: Fields) -> Assertion | None:
    """Проверить дословную вторую фразу. Не переносить на неё автора, дозу и дату вопроса."""
    quote = doc.text[start:end]
    if (
        assertion is None
        and "?" not in quote
        and not (fields.fact_type == "medication" and _BREAK.search(_fold(quote).rstrip(".!; ")))
    ):
        return None
    if assertion is not None and (not isinstance(assertion, str) or not assertion.strip()):
        raise ValueError()
    left = max(doc.text.rfind(mark, 0, start) for mark in "\n.!?;") + 1
    full = _fold(doc.text[left:end]).rstrip(" .!;\t")
    if full.endswith("?") or not re.match(r"^[ \t]*(?:[.!;\n\r]|$)", doc.text[end:]):
        raise ValueError()
    # Отдельная строка после знака препинания всё ещё является одной границей.
    split = _BREAK.search(full)
    if not split or split.start() < start - left:
        raise ValueError()
    topic_author, topic = _speaker(full[: split.start()].strip())
    second = full[split.end() :].lstrip()
    if not second or _BREAK.search(second) or re.search(r"\n\s*\n", full):
        raise ValueError()
    author, reply = _speaker(second)
    reply = reply.lstrip("—–- ")
    offset = left + len(full) - len(reply)
    if assertion is not None:
        original = doc.text[offset:end]
        with_speaker = doc.text[left + len(full) - len(second) : end]
        if assertion not in (
            original,
            with_speaker,
            original.rstrip(" .!;\t"),
            with_speaker.rstrip(" .!;\t"),
        ):
            raise ValueError()
    question = "?" in split[0]
    if question and topic_author not in {None, "clinician"}:
        raise ValueError()
    if not question and not author:
        author = topic_author
    if not author and doc.doc_type == "interview_transcript" and (not topic_author or "\n" in full):
        author = "patient"
    if author != fields.author or author not in {"patient", "informant"}:
        raise ValueError()
    rules = _language()
    if any(pattern.search(reply) for pattern in rules["reported_by"].values()):
        raise ValueError()
    if re.search(r"\b(?:маме|папе|матери|отцу|брату|сестре|сыну|дочери|жене|мужу)\b", topic):
        raise ValueError()
    if subject_of(topic, topic_author or fields.author) != "patient" or subject_of(reply, author) != "patient":
        raise ValueError()
    if author == "informant" and not re.search(r"\bпациент\w*\b", reply):
        raise ValueError()
    terms = _matches(topic)
    if (
        len(terms) != 1
        or terms[0].term.fact_type != fields.fact_type
        or terms[0].start + full.find(topic) < start - left
    ):
        raise ValueError()
    if any(t.term.fact_type in {"medication", fields.fact_type} for t in _matches(reply)):
        raise ValueError()
    if rules["allergy_context"].search(topic) or (not question and _NEGATIVE.search(topic)):
        raise ValueError()
    _check_reply(fields, topic, reply, question)
    dates = find_time_mentions(topic, doc.doc_date)
    anchor = None
    if re.search(r"\b(?:через|спустя)\b", reply):
        if question or len(dates) != 1 or dates[0].precision != "day" or dates[0].approximate:
            raise ValueError()
        anchor = dates[0].value
    return Assertion(offset, reply, anchor)
