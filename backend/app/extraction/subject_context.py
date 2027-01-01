"""Проверка принадлежности высказываний и точных границ соседних реплик."""

import re

from .language import (
    ASSERTION_BREAK,
    CLINICAL_TYPES,
    _main_form,
    has_dependent_person_form,
    has_predicate,
    has_speech_recipient,
    needs_antecedent,
    person_cases,
    possible_possessor,
    reported_author,
    speaker,
    subject_of,
    third_party_reference,
)
from .language import language as _language
from .term_matching import _fold, _matches


def term_anchor(text: str, item: dict) -> tuple[int, int] | None:
    """Вернуть абсолютное место термина в цитате. Номер факта и тему фразы не используем."""
    start, end = item.get("start"), item.get("end")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
        return None
    phrase = _fold(text[start:end])
    if item.get("code"):
        spans = [
            (start + hit.start, start + hit.end) for hit in _matches(phrase)
            if hit.term.code == item["code"] and hit.term.fact_type == item.get("fact_type")
        ]
    else:
        literal = item.get("term_candidate") or item.get("term_literal") or item.get("label")
        if not isinstance(literal, str) or not literal.strip():
            return None
        pattern = r"(?<!\w)" + re.escape(_fold(literal.strip())) + r"(?!\w)"
        spans = [(start + m.start(), start + m.end()) for m in re.finditer(pattern, phrase)]
    spans = [
        (a, b) for a, b in spans
        if not (a and text[a - 1].isalnum() and text[a].isalnum())
        and not (b < len(text) and text[b].isalnum() and text[b - 1].isalnum())
    ]
    if "_literal_span" in item:
        expected = item["_literal_span"]
        if not isinstance(expected, (list, tuple)) or len(expected) != 2 or any(type(x) is not int for x in expected):
            return None
        spans = [span for span in spans if span == tuple(expected)]
    if "term_position" in item:
        if type(item["term_position"]) is not int:
            return None
        spans = [span for span in spans if span[0] == item["term_position"]]
    return spans[0] if len(spans) == 1 else None


def administrative_code(text: str, item: dict) -> tuple[int, int] | None:
    """Рубрика кода в строке бланка. Название организации не задаёт владельца диагноза."""
    if item["fact_type"] != "diagnosis" or not item.get("code") or item.get("negated") or item.get("evidence"):
        return None
    raw = text[item["start"]:item["end"]]
    phrase = _fold(raw)
    if not re.match(r"[А-ЯЁ]{2,}\s+", raw) or phrase.count(":") < 3 or "?" in phrase:
        return None
    title_end = re.search(r"\b[А-ЯЁ][а-яё]+\s*:", raw)
    if not title_end or not (anchor := term_anchor(text, item)):
        return None
    title = phrase[:title_end.start()]
    # В заголовке вида «… по обследованию работников» зависимое множественное
    # число обозначает категорию. Единственного владельца и получателя не заменяем.
    dependent = re.search(r"\bпо\s+([а-я]+)\s+([а-я]+)\b", title)
    if not dependent:
        return None
    head, group = (_main_form(word) for word in dependent.groups())
    if (
        head.POS != "NOUN" or head.case != "datv" or head.animacy != "inan"
        or group.number != "plur" or "gent" not in person_cases(dependent[2])
        or "■" in title or has_predicate(title)
    ):
        return None
    # Маски допустимы только как целые значения других полей.
    remainder = raw[:dependent.start()] + raw[dependent.end():]
    remainder = _fold(re.sub(r":\s*■+(?=\s*[А-ЯЁ][^:]+:)", ": ", remainder))
    if (
        subject_of(remainder, "unknown") != "patient" or third_party_reference(remainder)
        or reported_author(remainder) or _language()["first_person"].search(remainder)
        or re.search(r"■|\[|\b(?:его|ее|их|у|ему|ей|им)\b", remainder)
        or adjacent_subject(text, item["start"], phrase, "clinician")
    ):
        return None
    first, last = (p - item["start"] for p in anchor)
    headers = list(_language()["diagnosis_heading"].finditer(phrase[:first]))
    if not headers or phrase[headers[-1].end():first].strip() or phrase[last:].strip(" ."):
        return None
    before = phrase[:headers[-1].start()].rsplit(":", 1)[-1]
    if _language()["uncertainty"].search(before) or _language()["negation_after"].search(before):
        return None
    if not re.fullmatch(r"[а-яa-z]\d{2}(?:\.\d{1,2})?", phrase[first:last]):
        return None
    return item["start"] + headers[-1].start(), anchor[1]


_COMPLAINT = re.compile(r"\bжалоб(?:ы|а|у|ой|ами|ах|(?=\s+на\b))\b")
_PAIRS = {"(": ")", "[": "]", "«": "»", "“": "”", '"': '"'}
_ASIDE = re.compile(r'"[^"]*"|«[^»]*»|“[^”]*”|\([^()]*\)')


def _list_parts(text: str):
    """Вложенные цитаты и скобки не разделяют однородные элементы перечня."""
    pairs = []
    start = 0
    for pos, char in enumerate(text):
        if pairs and char == pairs[-1]:
            pairs.pop()
        elif char in _PAIRS:
            pairs.append(_PAIRS[char])
        elif char in _PAIRS.values():
            return
        elif not pairs and char == "," and not (
            text[pos - 1:pos].isdigit() and text[pos + 1:pos + 2].isdigit()
        ):
            yield start, pos
            start = pos + 1
    if not pairs:
        yield start, len(text)


def _aside_participant(part: str, limit: int, author: str) -> bool:
    """Вложенное пояснение следует за жалобой, его участник не владеет самой жалобой."""
    outside = _ASIDE.sub(" ", part)
    if not outside.strip() or third_party_reference(outside) or subject_of(outside, author) != "patient":
        return False
    for aside in _ASIDE.finditer(part):
        if not third_party_reference(aside[0]):
            continue
        # Родительный может указывать владельца, а цитата с отдельным
        # говорящим или с самим термином требует самостоятельной проверки.
        if aside.start() < limit or ":" in aside[0] or subject_of(aside[0], author) == "other":
            return False
        if possible_possessor(aside[0]):
            return False
    return True


def complaint_subject(text: str, doc_type: str, item: dict) -> str | None:
    """Проверить владельца элемента списка, не перенося на него участников соседних пояснений."""
    author = item.get("author")
    if (
        doc_type not in CLINICAL_TYPES or item.get("fact_type") != "symptom"
        or author not in {"patient", "clinician"} or item.get("_subject_evidence")
        or item.get("evidence") or item.get("subject") == "other" or item.get("model_subject") == "other"
        or item.get("subject_position") is not None or item.get("quality_issue") == "author"
    ):
        return None
    anchor = term_anchor(text, item)
    if not anchor:
        return None
    first, last = anchor
    left = max(text.rfind(mark, 0, first) for mark in "\n.!?;") + 1
    stop = re.search(r"[.!?;\n]", text[last:])
    right = last + stop.start() if stop else len(text)
    phrase = _fold(text[left:right])
    heading = _COMPLAINT.search(phrase)
    if not heading or left + heading.end() > first or text[right:right + 1] == "?":
        return None
    role, body = speaker(phrase)
    source = reported_author(phrase, role)
    if (source and source != author) or _language()["unclear_subject"].search(body):
        return None
    if adjacent_subject(text, left, phrase, author) or (author == "clinician" and _language()["first_person"].search(body)):
        return None
    parts = list(_list_parts(phrase))
    if len(parts) < 2 or parts[-1][1] != len(phrase):
        return None
    owner = "patient"
    for start, end in parts:
        part = phrase[start:end]
        current = part.strip()
        target = left + start <= first < left + end
        if target and last > left + end:
            return None
        if _language()["new_subject"].match(current):
            owner = "patient"
        if re.search(r"■|\[(?:имя|скрыто)\]|\b(?:он[аи]?|у (?:него|нее|них)|ему|ей|им)\b", current):
            owner = "unclear"
        local = subject_of(current, author)
        if local == "other":
            owner = "other" if subject_of(_ASIDE.sub(" ", current), author) == "other" else "unclear"
        elif (local == "unclear" or third_party_reference(current)) and not _aside_participant(
            part, last - left - start if target else 0, author
        ):
            owner = "unclear"
        if target:
            return owner
    return None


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


def recipient_statement(doc, item: dict) -> bool:
    """Проверить главную часть сообщения, даже если его адресат ошибочно назван информантом."""
    if (
        doc.doc_type not in CLINICAL_TYPES or item.get("fact_type") != "symptom"
        or item.get("model_subject") != "patient" or item.get("subject") == "other"
        or item.get("_subject_evidence") or item.get("evidence") or item.get("subject_position") is not None
        or item.get("quality_issue") not in {None, "subject", "author"} or not term_anchor(doc.text, item)
    ):
        return False
    start, end = item["start"], item["end"]
    left = max(doc.text.rfind(mark, 0, start) for mark in "\n.!?;") + 1
    if doc.text[left:start].strip() or re.match(r"\s*\?", doc.text[end:]):
        return False
    phrase = _fold(doc.text[start:end]).strip()
    claim = _attributed_clause(phrase, item)
    if (
        not has_speech_recipient(claim) or subject_of(claim, "clinician") != "patient"
        or third_party_reference(claim) or reported_author(phrase)
        or _language()["first_person"].search(phrase)
        or re.search(r"[?■\n]|\b(?:он[аи]?|у (?:него|нее|них)|ему|ей|им)\b", claim)
        or adjacent_subject(doc.text, left, phrase, "clinician")
    ):
        return False
    return patient_subject_supported(doc, {**item, "author": "clinician", "quality_issue": None})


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
    listed = complaint_subject(doc.text, doc.doc_type, item)
    if listed is not None:
        return listed == "patient"
    if item.get("code") and item["fact_type"] == "symptom" and not term_anchor(doc.text, item):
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
