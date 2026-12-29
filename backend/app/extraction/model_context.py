"""Проверка связи между темой разговора и следующей репликой в документе."""

import re
from dataclasses import dataclass
from datetime import date

from ..facts.schema import Fields
from ..morphology import analyzer
from .dates import find_time_mentions
from .language import language as _language
from .language import reported_author, speaker, subject_of
from .rules import _DOSE_RE, _FREQUENCY, _actions, _fold, _matches

_BREAK = re.compile(r"[!?;]+|(?<!\bтаб)\.(?!\d)|\n+")
_NEGATIVE = re.compile(r"\b(?:нет|не|никогда|отрицаю|отсутству\w*)\b")
_HESITATION = re.compile(r"\b(?:не (?:помню|знаю|уверен\w*)|может быть|вроде|кажется|бы)\b")
_COLLOQUIAL = {
    "stop": re.compile(
        r"\b(?:забросил[аи]?|бросил[аи]?|перестал[аи]?|прекратил[аи]?|отказал(?:ся|ась|ись))\b"
    ),
    "taking": re.compile(r"\b(?:глотаю|пропиваю|выпиваю|допиваю|сижу на нем|сижу на ней)\b"),
    "change": re.compile(r"\b(?:убавил[аи]?|прибавил[аи]?|сбавил[аи]?|сократил[аи]?)\b"),
}


@dataclass(frozen=True)
class Assertion:
    start: int
    text: str
    narrative_anchor: date | None


def _check_reply(fields: Fields, topic: str, reply: str, question: bool, scope: str | None = None):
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
    # Короткий ответ без разбора модели поддерживаем для прежних форматов.
    if not scope and bool(_NEGATIVE.search(reply)) != fields.negated:
        raise ValueError()
    if fields.fact_type == "symptom":
        if question and scope and len(reply.split()) > 1:
            return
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
                not fields.negated
                and fields.dose
                and re.match(r"(?:только\s+)?по\s+", reply)
                and _DOSE_RE.search(reply)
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


def resolve_assertion(
    doc, start: int, end: int, assertion: str | None, fields: Fields, scope: str | None = None
) -> Assertion | None:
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
    topic_author, topic = speaker(full[: split.start()].strip())
    second = full[split.end() :].lstrip()
    if not second or _BREAK.search(second) or re.search(r"\n\s*\n", full):
        raise ValueError()
    author, reply = speaker(second)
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
    if reported_author(reply):
        raise ValueError()
    if (
        subject_of(topic, topic_author or fields.author) != "patient"
        or subject_of(reply, author) != "patient"
    ):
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
    if _language()["allergy_context"].search(topic) or (not question and _NEGATIVE.search(topic)):
        raise ValueError()
    _check_reply(fields, topic, reply, question, scope)
    dates = find_time_mentions(topic, doc.doc_date)
    anchor = None
    if re.search(r"\b(?:через|спустя)\b", reply):
        if question or len(dates) != 1 or dates[0].precision != "day" or dates[0].approximate:
            raise ValueError()
        anchor = dates[0].value
    return Assertion(offset, reply, anchor)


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


def quoted_frequency(
    value: str, text: str, terms: list, scope: str | None = None, kind: str = "medication"
) -> str:
    """Модель объясняет частоту, сервер сверяет источник и единственность привязки."""
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise ValueError()
    phrase = _fold(value)
    if sum(t.term.fact_type == kind for t in terms) > 1:
        raise ValueError()
    if scope:
        matches = list(re.finditer(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text))
        if (
            len(matches) != 1
            or _matches(phrase)
            or _actions(phrase)
            or _DOSE_RE.search(phrase)
            or not any(c.isalpha() for c in phrase)
            or "\n" in phrase
            or phrase == text
        ):
            raise ValueError()
        # Не допускаем обрезку исходного выражения до другого режима.
        if any(
            m.start() < matches[0].end()
            and matches[0].start() < m.end()
            and not (matches[0].start() <= m.start() and m.end() <= matches[0].end())
            for m in _FREQUENCY.finditer(text)
        ):
            raise ValueError()
        return text[matches[0].start() : matches[0].end()]
    if kind != "medication" or sum(t.term.fact_type == kind for t in terms) != 1:
        raise ValueError()
    # Совместимость с более ранним форматом, не содержащим интерпретации.
    known = list(_FREQUENCY.finditer(text))
    if known:
        if [m[0] for m in known] != [phrase]:
            raise ValueError()
        return phrase
    # Свободная формулировка остаётся подсказкой до подтверждения врачом.
    if not re.fullmatch(r"[а-я]+(?:[ -][а-я]+){1,9}", phrase):
        raise ValueError()
    matches = list(re.finditer(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text))
    if len(matches) != 1 or _NEGATIVE.search(text) or _actions(phrase) or _matches(phrase):
        raise ValueError()
    # Проверяем форму обстоятельства и запрещаем превращать в режим целое утверждение.
    tokens = [analyzer().parse(word)[0].tag.POS for word in phrase.split()]
    if not re.match(r"^(?:по|после|перед|через|кажд\w+)\s+", phrase):
        raise ValueError()
    if "NOUN" not in tokens or any(t in {"VERB", "INFN", "NPRO"} for t in tokens):
        raise ValueError()
    if find_time_mentions(phrase, None) or _language()["uncertainty"].search(text):
        raise ValueError()
    return phrase


def check_scope(scope: str | None, fields: Fields, frequency: str | None):
    """Проверить согласованность полей ответа. Область отрицания определяет модель."""
    if scope is None:
        return
    if scope not in ("affirmed", "denied", "frequency", "other", "unclear"):
        raise ValueError()
    if "negated" not in fields.model_fields_set or fields.negated != (scope == "denied"):
        raise ValueError()
    if scope == "frequency" and (
        fields.fact_type not in {"medication", "event", "symptom"}
        or not frequency
        or (fields.fact_type == "medication" and fields.action != "taking")
    ):
        raise ValueError()
    if scope == "unclear" and not fields.uncertain:
        raise ValueError()
    if fields.action == "not_taking" and scope != "denied":
        raise ValueError()
