"""Источник отдельного утверждения внутри клинической записи."""

import re
from dataclasses import dataclass

from ..morphology import analyzer
from .language import (
    CLINICAL_TYPES,
    boundaries,
    person_cases,
    reported_author,
    speaker,
    subject_of,
)
from .subject_context import adjacent_subject, complaint_subject, term_anchor
from .term_matching import _fold

_COMPLAINT = re.compile(
    r"(?:предъявля\w*|предъявил[аи]?|сообща\w*|сохраня\w*)\s+(?:о\s+)?жалоб\w*\b|"
    r"жалует(?:ся|есь)\b|жалов(?:ался|алась)\b|субъективно\s+отмеча\w*\b|"
    r"жалоб\s*[:—–-]?\s*(?:на\s+|$)"
)
_COMPLAINT_EVIDENCE = re.compile(r"\b(?:на\s+основании|с\s+учетом)\s+жалоб\s+на\s+")
_HEADING = re.compile(
    r"жалобы\b(?:\s+(?:при\s+поступлении|на\s+текущ(?:ее|ий)\s+(?:время|момент)|"
    r"по\s+основному\s+заболеванию))?\s*[:.]?"
)
_OBSERVATION = re.compile(
    r"объективно\b|(?:психическ\w*|соматическ\w*|неврологическ\w*|локальн\w*)\s+статус\b|"
    r"физикальное\s+исследование\b|(?:при|на)\s+(?:осмотре|аускультации|пальпации|перкуссии)\b|"
    r"по\s+данным\s+(?:осмотра|обследования|исследования|экг|ээг|узи)\b"
)
_REPORT_PREFIX = re.compile(r"\bсо\s+слов\b(?:\s+([а-я]+|■+))?")
_ACTOR_REPORT = re.compile(
    r"\b([а-я]+)\s+(?:не\s+)?(сообщ\w*|рассказ\w*|рассказыва\w*|утвержда\w*|"
    r"отмеча\w*|отмети\w*|жалуется|жалов\w*|пожалова\w*|отрица\w*|предъявля\w*|"
    r"говор\w*|выяви\w*|зафиксирова\w*|измери\w*)\b"
)
_DENIAL = re.compile(r"\bотрица(?:ет|л[аи]?)\b")
_REPORT_PRONOUN = re.compile(r"\b(?:у\s+(?:нее|него|них)|(?:что|будто)\s+он[аи]?)\b|[,:]\s*он[аи]?\b")
_UNKNOWN_PERSON = re.compile(r"■|\[(?:имя|скрыто)\]")
_CLAUSE_HEAD = re.compile(r"^\s*|:\s*")
_WORD = re.compile(r"[а-я]+")
_QUOTED = re.compile(r'«[^»]*»|"[^"]*"|“[^”]*”')
_PARENTHESIS = re.compile(r"\([^()]*\)")


@dataclass(frozen=True)
class _Cue:
    start: int
    end: int
    role: str | None
    explicit: bool


def _statement(text: str, position: int) -> tuple[str, int, int]:
    """Вернуть строку и начало высказывания, содержащего термин."""
    left = text.rfind("\n", 0, position) + 1
    right = text.find("\n", position)
    line = _fold(text[left:right if right != -1 else len(text)])
    start, end = 0, len(line)
    for stop in boundaries(_PARENTHESIS.sub(_blank, line)):
        if stop.start() >= position - left:
            end = stop.start()
            break
        start = stop.end()
    return line[start:end], left + start, left


def _blank(match: re.Match) -> str:
    return " " * len(match[0])


def _unquoted(phrase: str) -> str:
    """Сохранить позиции и отделить действующих лиц внутри прямой речи."""
    return _QUOTED.sub(_blank, phrase)


def _actor_role(noun: str, verb: str) -> str | None:
    role = speaker(f"{noun}:")[0]
    if role != "informant":
        return role
    predicates = [form.tag for form in analyzer().parse(verb) if form.tag.POS == "VERB"]
    # У «матери» совпадают дательный единственного и именительный множественного.
    # Согласование с глаголом отличает адресата сообщения от того, кто сообщает.
    if any(
        form.tag.case == "nomn" and form.tag.number == predicate.number
        and (not predicate.gender or not form.tag.gender or form.tag.gender == predicate.gender)
        for form in analyzer().parse(noun)
        for predicate in predicates
    ):
        return role
    return None


def _source_cues(phrase: str) -> list[_Cue]:
    cues = []
    role, body = speaker(phrase)
    if role:
        cues.append(_Cue(0, len(phrase) - len(body), role, True))
    phrase = _unquoted(phrase)
    for match in _REPORT_PREFIX.finditer(phrase):
        origin = reported_author(match[0])
        if origin is not None or match[1] and match[1].startswith("■"):
            cues.append(_Cue(match.start(), match.end(), origin, True))
        elif match[1] is None:
            # В рубрике «Жалобы: со слов: …» уточнение не задаёт новое лицо.
            continue
        elif match[1] not in {"на", "при", "жалобы"}:
            cues.append(_Cue(match.start(), match.end(), None, True))
    for match in _ACTOR_REPORT.finditer(phrase):
        origin = _actor_role(*match.groups())
        if origin:
            cues.append(_Cue(match.start(), match.end(), origin, True))
    return cues


def _scope(phrase: str, position: int, clinical: bool) -> tuple[int, int]:
    """Запись может перечислять отдельные утверждения разных авторов через запятую."""
    cues = _source_cues(phrase)
    outer = _unquoted(phrase)
    if clinical:
        cues.extend(
            _Cue(match.start(), match.end(), "clinician", False)
            for match in _OBSERVATION.finditer(outer)
        )
    left = content_start = 0
    for cue in sorted(cues, key=lambda match: match.start):
        prefix = outer[content_start:cue.start].rstrip()
        independent = prefix.endswith(",") or (
            not cue.explicit and outer[cue.end:].lstrip().startswith(":")
        )
        if independent and phrase[content_start:cue.start].strip(" ,:—–-"):
            if position < cue.start:
                return left, cue.start
            left = cue.start
        content_start = max(content_start, cue.end)
    return left, len(phrase)


def _complaint_cue(text: str, offset: int, line_start: int, phrase: str, limit: int) -> _Cue | None:
    """Связать жалобу с её рубрикой или ближайшим отдельным заголовком."""
    for marker in _CLAUSE_HEAD.finditer(phrase, 0, limit):
        if match := _COMPLAINT.match(phrase, marker.end(), limit):
            return _Cue(match.start(), match.end(), "patient", False)
        if heading := _HEADING.match(phrase, marker.end(), limit):
            # «Жалобы матери» не является безличной рубрикой пациента.
            following = _WORD.match(phrase[heading.end():].lstrip())
            if not following or "gent" not in person_cases(following[0]):
                return _Cue(heading.start(), heading.end(), "patient", False)
    outer = _unquoted(phrase)
    if evidence := _COMPLAINT_EVIDENCE.search(outer, 0, limit):
        return _Cue(evidence.start(), evidence.end(), "patient", False)
    for match in _COMPLAINT.finditer(outer, 0, limit):
        if match[0].startswith(("предъявля", "предъявил")):
            return _Cue(match.start(), match.end(), "patient", False)
    for heading in _HEADING.finditer(outer, 0, limit):
        if text[offset + heading.start()].isupper() and outer[:heading.start()].rstrip().endswith(")"):
            return _Cue(heading.start(), heading.end(), "patient", False)
    if offset == line_start and line_start:
        previous = _fold(text[text.rfind("\n", 0, line_start - 1) + 1:line_start - 1]).strip()
        if _HEADING.fullmatch(previous):
            return _Cue(0, 0, "patient", False)
    return None


def _patient_supported(text: str, doc_type: str | None, offset: int, phrase: str, item: dict) -> bool:
    if item.get("subject") in {"other", "unclear"} or item.get("model_subject") == "other":
        return False
    if (
        _UNKNOWN_PERSON.search(phrase) or _REPORT_PRONOUN.search(phrase)
        or adjacent_subject(text, offset, phrase, "patient")
    ):
        return False
    listed = complaint_subject(text, doc_type, item)
    if listed is not None:
        return listed == "patient"
    return subject_of(phrase, "patient") == "patient"


def _claim(text: str, doc_type: str | None, item: dict) -> tuple[str, int, int, int, int | None] | None:
    start, end = item.get("start"), item.get("end")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
        return None
    anchor = term_anchor(text, item)
    position = anchor[0] if anchor else start
    phrase, offset, line_start = _statement(text, position)
    if text[offset + len(phrase):offset + len(phrase) + 1] == "?":
        return None
    # Без уникального термина допустима только одна фраза без конкурирующих ролей.
    if not anchor and _fold(text[max(start, offset):end]).strip(" \t.!") != phrase.strip(" \t.!"):
        return None
    left, right = _scope(phrase, position - offset, doc_type in CLINICAL_TYPES)
    if not anchor and (left or right < len(phrase)):
        return None
    offset += left
    return phrase[left:right], offset, line_start, position - offset, anchor[1] - offset if anchor else None


def asserted_author(text: str, doc_type: str | None, item: dict) -> str | None:
    """Определить автора по локальному свидетельству, если его роль установлена."""
    claim = _claim(text, doc_type, item)
    if claim is None:
        return None
    phrase, offset, line_start, relative, anchor_end = claim
    cues = _source_cues(phrase)
    if doc_type in CLINICAL_TYPES:
        outer = _unquoted(phrase)
        limit = anchor_end if anchor_end is not None else len(phrase)
        if complaint := _complaint_cue(text, offset, line_start, phrase, relative or limit):
            cues.append(complaint)
        cues.extend(
            _Cue(match.start(), match.end(), "clinician", False)
            for match in _OBSERVATION.finditer(outer, 0, limit)
        )
        if item.get("fact_type") == "symptom" and (denial := _DENIAL.search(phrase, limit)):
            cues.append(_Cue(denial.start(), denial.end(), "patient", False))
    if anchor_end is not None:
        cues = [
            cue for cue in cues if cue.start <= relative
            or cue.explicit and not phrase[anchor_end:cue.start].strip(" ,—")
            or not cue.explicit and cue.role == "patient" and _DENIAL.match(phrase, cue.start)
        ]
    if not cues:
        return None
    # Внутри рассказа «со слов …» происхождение не переходит к лицу из
    # пересказа. Объективная рубрика открывает отдельное наблюдение.
    explicit = [cue for cue in cues if cue.explicit]
    if explicit:
        introduced = [cue for cue in explicit if _REPORT_PREFIX.match(phrase, cue.start)]
        if not introduced and (voice := speaker(phrase))[0]:
            speaker_end = len(phrase) - len(voice[1])
            # В клинической записи врач может явно представить сообщение другого лица.
            reported = [cue for cue in explicit if cue.start == speaker_end]
            explicit = reported if voice[0] == "clinician" and doc_type in CLINICAL_TYPES else []
            if not explicit:
                explicit = [_Cue(0, speaker_end, voice[0], True)]
        origins = {cue.role for cue in introduced or explicit}
        if len(origins) != 1:
            return None
        role = origins.pop()
        if role == "patient" and not _patient_supported(text, doc_type, offset, phrase, item):
            return None
        return role
    if doc_type not in CLINICAL_TYPES:
        return None
    cue = max(cues, key=lambda cue: cue.start)
    if cue.role == "clinician":
        return cue.role
    if item.get("intent") == "prescription" or item.get("fact_type") == "diagnosis":
        return None
    head = cue.start if _HEADING.match(phrase, cue.start) else 0
    if _patient_supported(text, doc_type, offset + head, phrase[head:], item):
        return "patient"
    return None


def unresolved_report_subject(text: str, doc_type: str, item: dict) -> bool:
    """Родственник может сообщать о пациенте или о себе, местоимения недостаточно."""
    if item.get("author") != "informant" or item.get("subject", "patient") != "patient":
        return False
    claim = _claim(text, doc_type, item)
    return bool(claim and _REPORT_PRONOUN.search(claim[0]))
