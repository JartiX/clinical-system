"""Область отрицания и проверка продолжения фразы на следующей строке."""

import re

from ..morphology import analyzer
from .language import has_predicate, intervening_adverbial
from .language import language as _language
from .term_matching import Match, _matches

_LIST = re.compile(r"[\s,]*(?:(?:и|или|либо|ни)\s+)?")
_NEGATION_BARRIER = re.compile(r"[,:(]?\s*(?:есть|появил\w*|отмеча\w*|жалобы\s+на)\b")
_NOT_REPORTED = re.compile(r"\bне\s+высказ\w*")
_NEGATION_SUBJECT = re.compile(
    r"[\s,:()—-]*(?:(?:у\s+(?:меня|него|нее|пациент\w*|больн\w*)|я|он[а]?|пациент\w*|"
    r"больной|больная|также|тоже|сейчас|сегодня|больше|теперь|по-прежнему|уже|вообще|и\s+вовсе)\s+){0,4}"
)


def _denial_markers(pattern, text: str):
    # «Отрицательная динамика» не содержит глагола «отрицать».
    for marker in pattern.finditer(text):
        if not marker[0].startswith("отрица") or has_predicate(marker[0]):
            yield marker


def reaction_span(clause: str, hit: Match) -> tuple[int, int] | None:
    """В скобках после указания непереносимости описывают её проявления."""
    if hit.term.fact_type not in {"symptom", "event"}:
        return None
    left = clause.rfind("(", 0, hit.start)
    if left < 0:
        return None
    right = clause.find(")", left + 1)
    if right < hit.end or "(" in clause[left + 1:right] or "\n" in clause[left:right]:
        return None
    before = re.split(r"[.;!?\n]", clause[:left])[-1].strip()
    # Отрицание самого рассказа о реакции относится ко всей группе.
    if next(_denial_markers(_language()["negation_before"], before), None):
        return None
    words = re.findall(r"\b[а-я]+\b", before)
    for i in range(len(words) - 1, -1, -1):
        forms = analyzer().parse(words[i])
        if forms[0].normal_form == "непереносимость":
            return left + 1, right
        if forms[0].tag.POS == "VERB":
            if i and words[i - 1] == "не" and any(f.normal_form == "переносить" for f in forms):
                return left + 1, right
            break
    return None


def _negation(clause: str, hits: list[Match], index: int) -> tuple[bool, bool]:
    """Вернуть полярность и необходимость сверки области отрицания."""
    rules = _language()
    hit = hits[index]
    left = index
    right = index
    while left > 0 and _LIST.fullmatch(clause[hits[left - 1].end : hits[left].start]):
        left -= 1
    while right + 1 < len(hits) and _LIST.fullmatch(clause[hits[right].end : hits[right + 1].start]):
        if hit.term.calculation == "ecg" and "," in clause[hits[right].end : hits[right + 1].start]:
            break
        right += 1
    before = clause[hits[left - 1].end if left else 0 : hits[left].start]
    after = clause[hits[right].end : hits[right + 1].start if right + 1 < len(hits) else len(clause)]
    # Общее сказуемое после перечисления («ни …, ни … у него больше нет»).
    suffix = _NEGATION_SUBJECT.match(after).end()
    if re.search(r"\bни\s+$", before) and (summary := re.match(r"ничего\s+", after[suffix:])):
        suffix += summary.end()
    rest = after[suffix:]
    if re.match(r"нету\b", rest):
        return True, False
    symptom = hit.term.fact_type == "symptom"
    if hit.term.fact_type in {"diagnosis", "symptom"} and re.match(r"отр(?:иц)?\b(?=\s|$|[,;])", rest):
        return True, True
    if hit.term.fact_type == "event" and re.search(r"\bне\s+$", before) and has_predicate(clause[hit.start:hit.end]):
        return True, False
    if marker := next(_denial_markers(rules["negation_after"], rest), None):
        if not marker.start():
            return True, False
        if symptom and intervening_adverbial(rest[:marker.start()]):
            return True, False
    if (
        hit.term.fact_type == "event" and (predicate := re.match(r"не\s+[а-я]+\b", rest))
        and has_predicate(predicate[0])
    ):
        # Отрицаться может завершение уже начавшегося события. Для незнакомого
        # сказуемого оставляем вопрос о смысле, а не утверждаем отсутствие.
        return bool(re.match(r"не\s+(?:проводил|состоял|выполнял|произош)\w*", predicate[0])), True
    if symptom and (report := _NOT_REPORTED.search(rest)):
        if not report.start() or intervening_adverbial(rest[:report.start()]):
            # Отсутствие высказывания не доказывает отсутствия самого переживания.
            return True, True
        if "," not in rest[:report.start()] and not has_predicate(rest[:report.start()]):
            return False, True
    if left < index and re.match(r"\s+(?:сохраня\w*|присутств\w*|беспокои\w*|есть|возник\w*)\b", after):
        return False, False
    prefixes = list(_denial_markers(rules["negation_before"], before))
    if symptom:
        prefixes.extend(_NOT_REPORTED.finditer(before))
    if prefixes:
        marker = max(prefixes, key=lambda match: match.start())
        tail = before[marker.end() :]
        if hit.term.fact_type == "event" and marker[0] == "без" and any(
            analyzer().parse(word)[0].tag.tense == "futr"
            for word in re.findall(r"\b[а-я]+\b", before[:marker.start()] + " " + after)
        ):
            # В прогнозе «без процедуры результата не будет» отрицается
            # результат, а факт проведения процедуры вообще не установлен.
            return False, True
        if marker[0] == "без" and tail.strip():
            # В «без эффекта» отрицается зависимое существительное перед фактом.
            head = re.match(r"\s*([а-я]+)", tail)
            if head and analyzer().parse(head[1])[0].tag.POS == "NOUN":
                return False, True
            if hit.term.fact_type == "event" and has_predicate(before[:marker.start()]):
                return False, True
        preceding = before[: marker.start()]
        # «Не определяю сроки события» не отрицает само событие.
        if (
            hit.term.fact_type == "event" and tail.strip() and re.search(r"\bне\s+", marker[0])
            and any(analyzer().parse(word)[0].tag.POS == "NOUN" for word in tail.split())
        ):
            return False, True
        if symptom and re.search(r"\bне\s+$", preceding):
            return False, True
        gap = preceding[_NEGATION_SUBJECT.match(preceding).end():]
        introduced_by_subject = left > 0 and "," in tail and (
            not gap or (symptom and intervening_adverbial(gap))
        )
        applies = (
            not introduced_by_subject
            and len(tail.split()) <= 5
            and not _NEGATION_BARRIER.search(tail)
            and not (symptom and has_predicate(tail))
            and not re.search(r"\bне\s+$", preceding)
        )
        return applies, applies and marker.re is _NOT_REPORTED
    if symptom and (negative := re.search(r"\bне\s+[а-я]+\b", rest)):
        gap = rest[:negative.start()]
        if not gap or intervening_adverbial(gap):
            return False, True
    return bool(re.search(r"\sне\s+(?:усилил\w*|усилива\w*|повышен\w*)$", clause[hit.start : hit.end])), False


def _negated(clause: str, hits: list[Match], index: int) -> bool:
    return _negation(clause, hits, index)[0]


def _continued_denial(clause: str, following: str) -> int:
    """Вернуть конец перенесённого сказуемого, не захватывая следующую реплику."""
    if not clause or clause.endswith((".", "!", "?", ":", ";")):
        return 0
    part = re.match(r"[ \t]*((?:[а-я]+[ \t]+){0,5}?(?:не\s+)?[а-я]+)(?=[ \t]*(?:[.,!;]|$))", following.rstrip("\r\n"))
    if not part:
        return 0
    predicate = part[1]
    marker = next(_denial_markers(_language()["negation_after"], predicate), None)
    if marker and marker.start():
        if not intervening_adverbial(clause.split()[-1] + " " + predicate[:marker.start()]):
            return 0
        predicate = predicate[marker.start():]
    if re.search(r"\bне$", clause):
        predicate = "не " + predicate
    if not (
        _NOT_REPORTED.fullmatch(predicate)
        or next(_denial_markers(_language()["negation_after"], predicate), None)
    ):
        return 0
    hits = _matches(clause)
    if not hits or hits[-1].term.fact_type != "symptom":
        return 0
    tail = clause[hits[-1].end :].removesuffix(" не")
    if has_predicate(tail) or re.search(r"[,;:!?]", tail):
        return 0
    return part.end()
