"""Локальное извлечение кандидатов со ссылками на исходный текст."""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from ..facts.medication import FREQUENCY as _FREQUENCY
from ..morphology import analyzer
from .catalog import Term
from .catalog import terms as _terms
from .dates import NUMBER, TimeMention, find_time_mentions, parse_number
from .language import (
    _END_INTAKE,
    _PAST_INTAKE,
    boundaries,
    conditional_event,
    has_predicate,
    intervening_adverbial,
    needs_antecedent,
    speaker,
    subject_of,
    temporal_boundary,
    third_party_reference,
)
from .language import language as _language
from .language import reported_author as _author
from .measurements import (
    bazett_results,
    dated_lab_row,
    lab_header,
    mask_decimal_intervals,
    normalized_unit,
    observation,
    study_context,
    study_lines,
    study_scopes,
)
from .series import split_series

_TRANSLATION = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯё",
    "abcdefghijklmnopqrstuvwxyzабвгдеежзийклмнопрстуфхцчшщъыьэюяе",
)


def _fold(text: str) -> str:
    # Замены символов не меняют смещения относительно исходного фрагмента.
    return text.translate(_TRANSLATION)


_ICD_CYRILLIC = str.maketrans(dict(zip("авсекмнортхуф", "abcekmhoptxyf", strict=True)))
_ICD = re.compile(r"(?<![\w-])[a-zавсекмнортхуф]\d{2}(?:\.\d{1,2})?(?![\w./-])")
_ATC = re.compile(r"[a-z]\d{2}[a-z]{2}\d{2}")
_LOINC = re.compile(r"\d{4,5}-\d")
_DATE_HEADING = re.compile(r"^\s*дата\s+(?:приема|визита|беседы|осмотра|консультации)\s*[:=]")
_LIST = re.compile(r"[\s,]*(?:(?:и|или|либо|ни)\s+)?")
_RANGE_START = re.compile(r"\b(?:с|от|начиная\s+с)\s*$")
_RANGE_END = re.compile(r"\s*(?:по|до|[-–—])\s*")
_VALUE = re.compile(
    rf"[\s:=(—–-]*(?:(?:состав(?:ил\w*|ляет)|повышен\w*|понижен\w*)\s+(?:до\s+)?)?"
    rf"(?P<cmp>[<>≤≥])?\s*(?P<value>{NUMBER})(?![\w])"
)
# Единый набор шаблонов для поиска единицы и её канонической записи.
_DOSE_UNITS = {
    "мкг": r"мкг|µg|mcg|микрограмм\w*",
    "мг": r"мг|mg|миллиграмм\w*",
    "г": r"г|g|грамм\w*",
    "мл": r"мл|ml",
    "МЕ": r"ме",
    "ЕД": r"ед",
    "таб.": r"таблет\w*|таб\.?",
    "капс.": r"капсул\w*",
    "кап.": r"капл\w*",
    "доз": r"доз\w*",
    "инг.": r"ингаляци\w*",
    "вдох.": r"вдох\w*",
}
_DOSE_RE = re.compile(
    rf"(?<![\w\d,./■])(?P<value>\d+(?:[.,]\d+)?/\d+(?:[.,]\d+)?|половин[ауеы]|{NUMBER})"
    rf"(?P<range>\s*[-–—]\s*(?:{NUMBER}))?"
    rf"\s*(?P<unit>{'|'.join(_DOSE_UNITS.values())})"
    r"(?P<daily>\s*/\s*(?:сутки|сут|день|day)|\s+в\s+(?:сутки|день))?(?!\w|\s*/)"
)
_STRENGTH = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:мкг|мг|mg|mcg)\s*/\s*(?:доз\w*|вдох\w*|мл|ml)\b")
_ORAL_FORM = re.compile("|".join(_DOSE_UNITS[key] for key in ("таб.", "капс.")))
_MASS_UNIT = re.compile("|".join(_DOSE_UNITS[key] for key in ("мкг", "мг", "г")))
_MASS = rf"\d+(?:[.,]\d+)?\s*(?:{_MASS_UNIT.pattern})\b"
_ALIAS_END = re.compile(
    rf"\s*(?:\)|(?:,\s*)?(?:(?:{_ORAL_FORM.pattern})\s+)?(?:по\s+)?{_MASS}\s*\)(?!\s*{_MASS}))"
)
_DOSE_LINK = re.compile(
    r"[\s,():—–-]*(?:(?:начать|продолжить)\s+)?(?:(?:прием|принимать)\s+)?(?:по\s+)?"
)
_HALF_OF_PRESCRIPTION = re.compile(
    r"\b(?:половин[ауеы]|пол|1/2)\s+(?:от\s+)?(?:назначенн\w*|прописанн\w*|рекомендованн\w*)\s+доз\w*"
)
_DURATION = re.compile(
    rf"(?<![\w.,/])(?P<duration>{NUMBER})\s+(?P<unit>день|дн(?:я|ей)|сут(?:ки|ок)|недел(?:ю|и|ь))(?!\w|\s+назад)"
)
_SINGLE_DURATION = re.compile(r"\bна\s+(день|сутки|неделю)\b")
_REASON = re.compile(r"\b(?:из[- ]за|по\s+причине|в\s+связи\s+с|так\s+как|потому\s+что)\s+(.+)")
_MEASUREMENT_MISSING = re.compile(
    r"\bне\s+(?:измер\w*|сдава\w*|определ\w*|провод\w*)|нет\s+(?:данных|результат\w*)\b"
)
_SEQUENCE = re.compile(r"^\s*(?:а\s+)?(?:потом|затем|теперь|через|спустя|впоследствии)\b")
_FORWARD = re.compile(r"\b(?:через|спустя)\s+")
_NEGATION_BARRIER = re.compile(r"[,:(]?\s*(?:есть|появил\w*|отмеча\w*|жалобы\s+на)\b")
_NOT_REPORTED = re.compile(r"\bне\s+высказ\w*")
_NEGATION_SUBJECT = re.compile(
    r"[\s,:()—-]*(?:(?:у\s+(?:меня|него|нее|пациент\w*|больн\w*)|я|он[а]?|пациент\w*|"
    r"больной|больная|также|тоже|сейчас|сегодня|больше|теперь|по-прежнему|уже|вообще|и\s+вовсе)\s+){0,4}"
)
_SPECIFIC_GRAVITY = re.compile(r"\b(?:уд\.?|удельн\w+)\s*$")
_CONTINUE_PLAN = re.compile(r"\bпродолж(?:ить|ать)\b(?:\s+(?:прием|принимать)\b)?")
_SELF_ACTION = re.compile(r"\b(?:самостоятельно|сам[аи]?)\b|^\s*(?:пациент(?:ка)?|больн(?:ой|ая))\b")
_PREVIOUS_DOSE = re.compile(rf"\bс\s+(?P<old>{NUMBER})\s+до\s*$")
_LIST_PREFIX = re.compile(r"[\s\-–—•*\d.)]+")
_CLINICAL_TYPES = {
    "psychiatric_exam",
    "specialist_consultation",
    "day_hospital",
    "referral",
    "emergency_visit",
    "discharge_summary",
    "progress_note",
    "stage_epicrisis",
    "instrumental_study",
}


@dataclass(frozen=True)
class Match:
    term: Term
    start: int
    end: int


@dataclass(frozen=True)
class Action:
    action: str
    intent: str
    start: int
    end: int


def _icd_code(code: str) -> str:
    return _fold(code).translate(_ICD_CYRILLIC).upper()


def _code_term(fact_type: str, code: str) -> Term | None:
    return next(
        (term for term in _terms() if term.fact_type == fact_type and term.code == code),
        None,
    )


def normalize_candidate(fact_type: str, label: str, code: str | None = None) -> tuple[str | None, str]:
    """Вернуть код и каноническую подпись, когда запись есть в локальном словаре."""
    clean_label = _fold(label).strip()
    clean_code = _fold(code or "").strip()
    if fact_type == "diagnosis" and _ICD.fullmatch(clean_code or clean_label):
        explicit_code = _icd_code(clean_code or clean_label)
        term = _code_term(fact_type, explicit_code) or _code_term(fact_type, explicit_code.split(".")[0])
        return explicit_code, term.label if term else label.strip()
    for term in _terms():
        if term.fact_type != fact_type:
            continue
        if clean_code and clean_code == _fold(term.code or ""):
            return term.code, term.label
    for term in _terms():
        if term.fact_type == fact_type and (
            clean_label == _fold(term.label) or term.pattern.fullmatch(clean_label)
        ):
            return term.code, term.label
    if fact_type == "medication" and _ATC.fullmatch(clean_code):
        return clean_code.upper(), label.strip()
    if fact_type == "measurement" and _LOINC.fullmatch(clean_code):
        return clean_code, label.strip()
    return None, label.strip()


def _needs_review(hit: Match, clause: str) -> bool:
    term = hit.term
    if term.extension:
        return True
    if not term.original_pattern:
        return False
    matched = term.original_pattern.match(clause, hit.start)
    return not matched or matched.end() != hit.end


def _matches(clause: str) -> list[Match]:
    matches = []
    for term in _terms():
        # Короткий синоним в объединённом шаблоне не должен укорачивать исходное
        # название, например отделять название анализа от его числового значения.
        spans = {(m.start(), m.end()) for m in term.pattern.finditer(clause)}
        if term.original_pattern:
            spans.update((m.start(), m.end()) for m in term.original_pattern.finditer(clause))
        matches.extend(Match(term, start, end) for start, end in sorted(spans, key=lambda s: (s[0], -s[1])))
    for match in _ICD.finditer(clause):
        code = _icd_code(match[0])
        term = _code_term("diagnosis", code) or _code_term("diagnosis", code.split(".")[0])
        related = next(
            (
                hit
                for hit in matches
                if hit.term.fact_type == "diagnosis"
                and (hit.term.code == code or hit.term.code == code.split(".")[0])
                and max(hit.start - match.end(), match.start() - hit.end) <= 12
            ),
            None,
        )
        if related:
            matches.remove(related)
            matches.append(
                Match(
                    Term(
                        "diagnosis",
                        code,
                        related.term.label,
                        extension=_needs_review(related, clause),
                    ),
                    min(related.start, match.start()),
                    max(related.end, match.end()),
                )
            )
        elif term or _language()["diagnosis_heading"].search(clause[: match.start()]):
            matches.append(
                Match(
                    Term(
                        "diagnosis",
                        code,
                        term.label if term else code,
                        extension=bool(term and term.extension),
                    ),
                    match.start(),
                    match.end(),
                )
            )
    # Даже уже опубликованное пополнение другого типа не вытесняет штатное
    # упоминание с контекстом, например название препарата перед дозой.
    original = [hit for hit in matches if not _needs_review(hit, clause)]
    candidates = sorted(
        (hit for hit in matches if not _needs_review(hit, clause) or not any(
            base.term.fact_type != hit.term.fact_type and base.start < hit.end and hit.start < base.end
            for base in original
        )),
        key=lambda hit: (-(hit.end - hit.start), hit.start),
    )
    selected = []
    for hit in candidates:
        if not any(other.start < hit.end and hit.start < other.end for other in selected):
            selected.append(hit)
    result: list[Match] = []
    for hit in sorted(selected, key=lambda hit: hit.start):
        if hit.term.code == "consultation":
            before, after = clause[:hit.start], clause[hit.end:]
            # Пустые реквизиты, рубрики и названия полей сами по себе не
            # устанавливают событие. Учитываем содержательное продолжение.
            if not re.search(r"[а-яa-z]", before + after) or re.search(r"\bдата\s+(?:\w+\s+){0,2}\(?$", before):
                continue
            if re.search(r"\bна\s+$", before) and any(
                form.tag.case == "loct" for form in analyzer().parse(clause[hit.start:hit.end])
            ):
                continue
            if any(f.term.code == hit.term.code and f.start > hit.start for f in selected) and not before.strip():
                continue
        if (
            hit.term.calculation == "weight"
            and _SPECIFIC_GRAVITY.search(clause[: hit.start])
            and not re.search(r"\d\s*уд\.?\s*$", clause[: hit.start])
        ):
            continue
        # Название в скобках поясняет то же вещество. Отдельные дозы не склеиваем.
        if (
            result
            and hit.term.fact_type == "medication"
            and hit.term.code
            and hit.term == result[-1].term
            and re.fullmatch(r"\s*\(\s*", clause[result[-1].end : hit.start])
            and _ALIAS_END.match(clause, hit.end)
        ):
            if _needs_review(hit, clause):
                result[-1] = hit
            continue
        result.append(hit)
    return result


_FORM_PREFIX = re.compile(r"[\s:_-]*(?:(?:т|табл?|капс?|р-р)\.?\s*)?")


def _actions(clause: str, meds: list[Match] | None = None) -> list[Action]:
    found = [
        Action("prescribed", "prescription", match.start(), match.end())
        for match in _CONTINUE_PLAN.finditer(clause)
        if not re.search(r"\bне\s+$", clause[: match.start()])
    ]
    for match in _END_INTAKE.finditer(clause):
        intent = "prescription" if match["form"] == "ить" else "actual"
        found.append(Action("stop", intent, match.start(), match.end()))
    for match in _PAST_INTAKE.finditer(clause):
        # У «принял» должно быть дополнение: «принял решение» не доказывает приём лекарства.
        if meds is None:
            meds = [hit for hit in _matches(clause) if hit.term.fact_type == "medication"]
        if not any(
            hit.start >= match.end()
            and re.fullmatch(r"\s*(?:(?:таблетку|капсулу)\s+)?", clause[match.end() : hit.start])
            or hit.end <= match.start() and not clause[hit.end : match.start()].strip()
            for hit in meds
        ) and not _DOSE_RE.match(clause[match.end() :].lstrip()):
            continue
        name = "not_taking" if match["negative"] else "taking"
        found.append(Action(name, "actual", match.start(), match.end()))
    for action, intent, pattern in _language()["actions"]:
        for match in pattern.finditer(clause):
            # Маркер с требованием прямой связи допустим только при самом
            # названии, с возможным обозначением формы или дозы между ними.
            if match.lastgroup == "direct":
                if re.search(r"\bне\s+$", clause[:match.start()]) and action in {"not_taking", "taking"}:
                    continue
                if meds is None:
                    meds = [hit for hit in _matches(clause) if hit.term.fact_type == "medication"]
                if not any(
                    hit.start >= match.end() and _FORM_PREFIX.fullmatch(clause[match.end():hit.start])
                    or hit.end <= match.start() and not _DOSE_RE.sub("", clause[hit.end:match.start()]).strip()
                    for hit in meds
                ):
                    continue
            # Изменение состояния или упоминание прошлого изменения дозы
            # не является распоряжением изменить препарат.
            if action == "change" and analyzer().parse(match[0].split()[0])[0].tag.POS == "NOUN":
                continue
            if action == "start" and intent == "context":
                # Наречия не разрывают составное сказуемое «начала часто делать».
                tail = clause[match.end():].split(",", 1)[0].split()
                verb = next((w for w in tail if analyzer().parse(w)[0].tag.POS != "ADVB"), None)
                if verb and analyzer().parse(verb)[0].tag.POS == "INFN":
                    continue
            if not any(other.start < match.end() and match.start() < other.end for other in found):
                found.append(Action(action, intent, match.start(), match.end()))
    return sorted(found, key=lambda match: match.start)


def _denial_markers(pattern, text: str):
    # «Отрицательная динамика» не содержит глагола «отрицать».
    for marker in pattern.finditer(text):
        if not marker[0].startswith("отрица") or has_predicate(marker[0]):
            yield marker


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


def _continued_unit(clause: str, following: str) -> int:
    """Единица из следующей строки относится к незавершённому численному результату."""
    if not clause or not clause[-1].isdigit() or not following.strip():
        return 0
    hits = _matches(clause)
    if not hits or not hits[-1].term.unit_pattern or hits[-1].term.calculation != "lab":
        return 0
    match = hits[-1].term.unit_pattern.match(following)
    if not match or not re.match(r"[ \t]*(?:[.,;|)]|$)", following[match.end():].rstrip("\r\n")):
        return 0
    return match.end()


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


def _distance(start: int, end: int, left: int, right: int) -> int:
    return max(0, left - end, start - right)


def _date_fields(
    clause: str,
    times: list[TimeMention],
    anchor: date | None,
    hit: Match,
    action: Action | None,
    ambiguous_context: bool,
) -> dict:
    if boundary := temporal_boundary(clause, hit.start):
        times = [mention for mention in times if mention.start >= boundary]
        ambiguous_context = True
    if hit.term.fact_type == "diagnosis":
        times = [
            t for t in times if not (t.start >= hit.end and (
                has_predicate(clause[hit.end:t.start]) or ":" in clause[hit.end:t.start]
            ))
            and not (t.end <= hit.start and has_predicate(clause[t.end:hit.start]) and "," in clause[t.end:hit.start])
        ]
    # Две даты интервала относятся к одному утверждению.
    ranges = {
        i: times[i + 1]
        for i, mention in enumerate(times[:-1])
        if _RANGE_START.search(clause[: mention.start])
        and _RANGE_END.fullmatch(clause[mention.end : times[i + 1].start])
    }
    range_ends = {end.start for end in ranges.values()}
    candidates = [(i, mention) for i, mention in enumerate(times) if mention.start not in range_ends]
    if candidates:
        left = min(hit.start, action.start) if action else hit.start
        right = max(hit.end, action.end) if action else hit.end
        i, first = min(candidates, key=lambda pair: _distance(pair[1].start, pair[1].end, left, right))
        end = ranges.get(i)
        if end and (not first.value or not end.value or first.value > end.value):
            return {"date": None, "precision": "unknown", "date_origin": "text"}
        if (
            hit.term.fact_type == "medication"
            and action
            and action.action in {"prescribed", "taking", "start", "change"}
            and re.search(r"\b(?:до|по)\s*$", clause[: first.start])
        ):
            start = (
                anchor if anchor and first.value and anchor <= first.value and not ambiguous_context else None
            )
            return {
                "date": start.isoformat() if start else None,
                "precision": "day" if start else "unknown",
                "date_origin": "document" if start else "unknown",
                "end_date": first.value.isoformat() if first.value else None,
                "end_precision": first.precision,
            }
        fields = {
            "date": first.value.isoformat() if first.value else None,
            "precision": first.precision,
            "date_origin": "text",
        }
        if first.approximate:
            fields["date_approximate"] = True
        if end and end.value and (not first.value or first.value <= end.value):
            fields["end_date"] = end.value.isoformat()
            fields["end_precision"] = end.precision
        if _RANGE_START.search(clause[: first.start]):
            fields["since"] = True
        return fields
    if not anchor or ambiguous_context:
        return {"date": None, "precision": "unknown", "date_origin": "unknown"}
    return {"date": anchor.isoformat(), "precision": "day", "date_origin": "document"}


def _format_dose(match: re.Match) -> str | None:
    unit = next(name for name, pattern in _DOSE_UNITS.items() if re.fullmatch(pattern, match["unit"]))
    value = match["value"]
    if "/" in value:
        if unit in {"таб.", "капс.", "мл"}:
            numerator, denominator = (float(part.replace(",", ".")) for part in value.split("/"))
            if not denominator:
                return None
            amount = f"{numerator / denominator:g}".replace(".", ",")
        else:
            amount = value.replace(".", ",")
    elif value.startswith("половин"):
        amount = "0,5"
    else:
        amount = str(parse_number(value)).replace(".", ",")
    if match["range"]:
        other = match["range"].strip().lstrip("-–—").strip()
        amount += "–" + str(parse_number(other)).replace(".", ",")
    return f"{amount} {unit}" + ("/сут" if match["daily"] else "")


def _dose(clause: str, start: int, end: int, times: list[TimeMention], *, name_start: int = 0) -> dict:
    strength = re.match(r"\s*\[([^\]]+)\]\s*,?\s*", clause[start:end])
    if strength:
        # В назначении «название [форма], разовая доза» значения могут различаться.
        fields = {}
        if mass := _DOSE_RE.fullmatch(strength[1].strip()):
            fields["strength"] = _format_dose(mass)
        if (actual := _DOSE_RE.match(clause, start + strength.end(), end)) and (dose := _format_dose(actual)):
            fields.update(dose=dose, dose_text=actual[0])
        return fields
    options = [
        item
        for item in _DOSE_RE.finditer(clause, start, end)
        if not any(item.start() < time.end and time.start < item.end() for time in times)
    ]
    if not options:
        return {}
    match = next(
        (item for item in reversed(options) if re.search(r"\bдо\s*$", clause[start : item.start()])),
        options[0],
    )
    dose = _format_dose(match)
    if dose is None:
        return {}
    fields = {"dose": dose, "dose_text": match[0]}
    if old := _PREVIOUS_DOSE.search(clause[start : match.start()]):
        amount = str(parse_number(old["old"])).replace(".", ",")
        fields["prior_dose"] = amount + " " + dose.split(" ", 1)[1]
    elif match != options[0] and re.search(r"\bс\s*$", clause[start : options[0].start()]):
        fields["prior_dose"] = _format_dose(options[0])
    elif len(options) == 2 and _DOSE_LINK.fullmatch(clause, options[0].end(), options[1].start()):
        return _form_dose(*options) or _form_dose(*reversed(options)) or fields
    elif len(options) == 1 and name_start and not clause[start : match.start()].strip():
        # «Половину таблетки препарата 25 мг»: форма и масса по разным сторонам названия.
        for count in _DOSE_RE.finditer(clause, 0, name_start):
            if not clause[count.end() : name_start].strip():
                return _form_dose(match, count) or fields
    return fields


def _form_dose(strength: re.Match, count: re.Match) -> dict:
    """Масса в одной таблетке и количество таблеток. Общую массу не вычисляем."""
    if (
        _MASS_UNIT.fullmatch(strength["unit"])
        and not strength["daily"]
        and not strength["range"]
        and _ORAL_FORM.fullmatch(count["unit"])
        and (quantity := _format_dose(count))
    ):
        return {"dose": quantity, "dose_text": count[0], "strength": strength[0]}
    return {}


def _medication_fields(
    clause: str,
    hit: Match,
    meds: list[Match],
    actions: list[Action],
    author: str,
    negated: bool,
    context: str | None,
    times: list[TimeMention],
) -> tuple[dict, Action | None]:
    index = meds.index(hit)
    previous_end = meds[index - 1].end if index else 0
    following_start = meds[index + 1].start if index + 1 < len(meds) else len(clause)
    # В списке может быть препарат, которого ещё нет в словаре. Не забираем
    # дозу и глагол из соседней позиции только потому, что имя не распознано.
    original_end = following_start
    for mark in re.finditer(r"(?<!\d),|,(?!\d)|\b(?:и|либо|или)\b", clause[hit.end:following_start]):
        prefix = clause[hit.start:hit.end + mark.start()]
        if prefix.count("(") > prefix.count(")"):
            continue
        tail = clause[hit.end + mark.end():following_start].lstrip()
        if original_end < len(clause) and _FREQUENCY.fullmatch(tail.strip()) and mark[0] == ",":
            following_start = hit.end + mark.start()
            break
        if re.match(r"(?:котор\w*|предпочита\w*|вместо)\b", tail):
            following_start = hit.end + mark.start()
            break
        # Уточнение дозы после запятой остаётся у текущего препарата.
        if re.match(r"(?:(?:в|по)\s+)?(?:\w+\s+)?доз(?:а|е|ой|ировку|ировка|ировке)\s*[:=–—-]?\s*\d", tail):
            continue
        if re.match(r"(?:[а-яa-z-]+\.?\s+){1,3}(?:■|\d)", tail) and not re.match(
            r"(?:по|до|затем|далее|через|с|утром|вечером|днем)\b", tail
        ):
            following_start = hit.end + mark.start()
            break
        if re.match(r"■|(?:т|табл?)\.?(?:\s|■)", tail) or re.search(r"\bт(?:абл?)?\.", tail) and _actions(tail, []):
            following_start = hit.end + mark.start()
            break

    def crosses_entry(marker: Action) -> bool:
        between = clause[min(hit.end, marker.end):max(hit.start, marker.start)]
        if not re.search(r",(?!\d)|\bи\b", between):
            return False
        # Даже если в справочнике нашёлся единственный препарат, явная доза
        # перед разделителем принадлежит предыдущей позиции назначения.
        return len(meds) > 1 or bool(_DOSE_RE.search(between))

    nearby = [
        item
        for item in actions
        if previous_end <= item.start
        and item.end <= following_start
        and not crosses_entry(item)
    ]
    action = min(nearby, key=lambda item: _distance(item.start, item.end, hit.start, hit.end), default=None)
    if (
        action is None
        and len(actions) == 1
        and following_start == original_end
        and not _DOSE_RE.search(clause, actions[0].end, meds[0].start)
        and (actions[0].end <= meds[0].start or actions[0].start >= meds[-1].end)
    ):
        action = actions[0]
    if action is None and index and re.search(r"(?:,|\bи)\s*(?:т(?:абл?)?\.?\s*)?$", clause[previous_end : hit.start]):
        previous_action = next((item for item in reversed(actions) if item.end <= hit.start), None)
        if (
            previous_action and previous_action.end <= meds[index - 1].start
            and not _DOSE_RE.search(clause, previous_action.end, meds[index - 1].start)
        ):
            action = previous_action
    if action:
        name, intent = action.action, action.intent
        if name in {"prescribed", "change", "stop", "start"} and re.search(
            r"\bне\s+(?:был[оаи]?\s+)?$", clause[: action.start]
        ):
            negated = True
    elif context == "prescription":
        name, intent = "prescribed", "prescription"
    elif context == "actual":
        name, intent = "taking", "actual"
    else:
        name, intent = "mention", "mention"
    if intent == "context":
        historical = name == "stop" and action and any(
            form.tag.POS == "PRTS" for form in analyzer().parse(clause[action.start:action.end])
        )
        intent = "prescription" if author == "clinician" and not historical and not _SELF_ACTION.search(clause) else "actual"
    if negated and name in {"start", "taking"} and intent == "actual":
        name = "not_taking"
    if name == "not_taking":
        negated = True
    fields = {"action": name, "intent": intent, "negated": negated}
    dosage = _dose(clause, hit.end, following_start, times, name_start=hit.start if not index else 0)
    if not dosage and index == 0:
        for dose in _DOSE_RE.finditer(clause, 0, hit.start):
            if not clause[dose.end():hit.start].strip():
                dosage = _dose(clause, dose.start(), hit.start, times)
    fields.update(dosage)
    if strength := _STRENGTH.search(clause, hit.end, following_start):
        fields["strength"] = strength[0]
    if len(list(_DOSE_RE.finditer(clause, hit.end, following_start))) > 1 and not (
        fields.get("strength") or fields.get("prior_dose") or fields.get("dose_fraction")
    ):
        fields.update(review_reason="meaning", quality_issue="dose")
    if _HALF_OF_PRESCRIPTION.search(clause, hit.end, following_start):
        fields["dose_fraction"] = 0.5
    frequency = _FREQUENCY.search(clause, hit.end, following_start)
    if not frequency:
        # В записи «утром первый, вечером второй» время стоит перед названием.
        left = clause.rfind(",", previous_end, hit.start) + 1 if index else 0
        for marker in _FREQUENCY.finditer(clause, left, hit.start):
            if index and (not left or clause[left:marker.start()].strip()):
                continue
            right = action.start if action and marker.end() <= action.start < hit.start else hit.start
            if _FORM_PREFIX.fullmatch(clause[marker.end():right]):
                frequency = marker
    if frequency:
        fields["frequency"] = frequency[0]
    portion = clause[hit.end:following_start]
    if schedule := re.search(
        r"(?<![■\w.,])\d+(?:[.,]\d+)?\s+(?:утром|вечером|днем|на ночь)"
        r"(?:\s*(?:,|и)\s*\d+(?:[.,]\d+)?\s+(?:утром|вечером|днем|на ночь))+", portion
    ):
        fields.update(frequency=schedule[0], review_reason="meaning", quality_issue="dose")
    condition = re.search(r"\bпри\s+(?!приеме\b|лечении\b)([а-я]+(?:\s+[а-я]+){0,3})\s*$", portion)
    if condition or re.search(r"\bпри\s+", portion) or re.match(r"\s*при\s+", clause[:hit.start]):
        fields.update(review_reason="meaning", quality_issue="condition")
        if condition and name != "stop" and not has_predicate(condition[1]):
            fields["reason"] = condition[0].strip()
    elif not action and re.search(r"\b(?:после|с)\s+\w+ени\w*\s+доз\w*\s*$", clause[:hit.start]):
        fields.update(review_reason="meaning", quality_issue="action")
    if name == "stop" and (reason := _REASON.search(clause, action.end if action else hit.end)):
        fields["reason"] = reason[1].strip(" ,;.")
    if (duration := _DURATION.search(clause, hit.end, following_start)) and not re.search(
        r"(?:\b(?:через|спустя|за|до|около|примерно|в)|[-–—])\s*$", clause[: duration.start()]
    ):
        days = parse_number(duration["duration"]) * (7 if duration["unit"].startswith("недел") else 1)
        if days >= 1 and int(days) == days:
            fields["duration_days"] = int(days)
    elif single := _SINGLE_DURATION.search(clause, hit.end, following_start):
        fields["duration_days"] = 7 if single[1] == "неделю" else 1
    return fields, action


def _measurement_fields(
    clause: str, hit: Match, negated: bool, times: list[TimeMention], right: int
) -> dict | None:
    term = hit.term
    # В «анализ от 12.03.2025 — 6 мг/л» число дня не является результатом.
    offset = hit.end
    for when in times:
        if when.start >= offset and re.fullmatch(r"[\s:]*((?:от|за|на)\s*)?", clause[offset : when.start]):
            offset = when.end
            break
    text = clause[offset:right]
    if term.calculation in {"lab", "qt", "qtc", "heart_rate", "pulse", "systolic", "diastolic", "ecg"}:
        if term.calculation != "ecg" and (negated or _MEASUREMENT_MISSING.match(text.lstrip(" :—-"))):
            return {"negated": True, "missing": True} if term.calculation == "lab" else None
        if term.calculation == "heart_rate":
            text = text.removeprefix(".")
        return observation(hit, clause, text)
    value = _VALUE.match(text)
    if not value:
        if negated or _MEASUREMENT_MISSING.match(text.lstrip(" :—-")):
            return {"negated": True, "missing": True}
        return None
    position = offset + value.start("value")
    if re.match(r"\s+\d|[.,]?■", text[value.end():]):
        # Результат с разрывом посередине нельзя использовать и для расчёта ИМТ.
        return None
    if any(time.start <= position < time.end for time in times):
        return None
    amount = parse_number(value["value"])
    unit_match = term.unit_pattern.match(text, value.end()) if term.unit_pattern else None
    tail = text[unit_match.end() if unit_match else value.end() :]
    if re.match(r"\s*(?:/|[-–—]\s*\d|[.,]\d)", tail):
        return None
    # Не подставлять единицу по умолчанию вместо явно указанной неизвестной.
    if not unit_match and re.match(
        r"\s*(?!(?:и|при|от|на|в|за|с|по|был\w*|рост|вес|имт)\b)[а-яa-z%µμ]", tail
    ):
        return None
    unit = None if term.unit_requires_match else term.unit
    if unit_match:
        unit = normalized_unit(unit_match[0])
        if unit.startswith(("балл", "из")) or term.calculation == "bmi":
            unit = term.unit
    if term.calculation == "height" and unit_match is None and 1 <= amount <= 3:
        unit = "м"
    return {"amount": amount, "unit": unit, **({"comparator": value["cmp"]} if value["cmp"] else {})}


def _read_clause(
    clause: str,
    start: int,
    end: int,
    anchor: date | None,
    author: str,
    context: str | None,
    previous: list[dict],
) -> list[dict]:
    rules = _language()
    author = _author(clause, author)
    if clause.endswith("?") and not rules["diagnosis_heading"].search(clause):
        return []
    hits = _matches(clause)
    meds = [hit for hit in hits if hit.term.fact_type == "medication"]
    actions = _actions(clause, meds)
    continued = []
    previous_meds = [fact for fact in previous if fact["fact_type"] == "medication"]
    has_titration = any(action.action == "change" for action in actions)
    sequence = _SEQUENCE.match(clause)
    has_transition = sequence and any(action.action in {"start", "change", "stop"} for action in actions)
    resumed_intake = any(a.action in {"taking", "not_taking"} for a in actions) and (
        _DOSE_RE.search(clause) or any(a.action == "not_taking" for a in actions)
    )
    if (
        not meds
        and len(previous_meds) == 1
        and previous_meds[0]["author"] == author
        and not previous_meds[0]["negated"]
        and not previous_meds[0]["uncertain"]
        and not previous_meds[0].get("review_reason")
        and (has_transition or resumed_intake or (has_titration or sequence) and _DOSE_RE.search(clause))
    ):
        term = previous_meds[0]
        continued = [Match(Term("medication", term["code"], term["label"]), 0, 0)]
        if not actions:
            actions = [Action("change", term["intent"], 0, 0)]
        meds = continued
    future_plan = any(
        action.intent == "prescription" and clause[action.start : action.end].split(" ", 1)[0].endswith("ть")
        for action in actions
    )
    if (
        any(action.intent == "prescription" for action in actions)
        and re.search(r"\b(?:до|по)\s+\d", clause)
        and not re.search(r"\b(?:с|от)\s+", clause)
        and not rules["history"].search(clause)
    ):
        future_plan = True
    time_sources = {
        fact["date"]: fact
        for fact in previous
        if fact.get("date")
        and fact["precision"] == "day"
        and fact.get("date_origin") == "text"
        and fact["author"] == author
        and not fact.get("negated")
        and not fact.get("uncertain")
        and not fact.get("review_reason")
    }
    previous_source = (
        next(iter(time_sources.values())) if len(time_sources) == 1 and _FORWARD.search(clause) else None
    )
    narrative_anchor = date.fromisoformat(previous_source["date"]) if previous_source else None
    date_text = mask_decimal_intervals(clause) if any(h.term.calculation == "lab" for h in hits) else clause
    times = find_time_mentions(
        date_text, anchor, prefer_future=future_plan, narrative_anchor=narrative_anchor
    )
    if meds and has_titration:
        # В записи «с 1.25 до 2.5 мг» первая дробь похожа на дату без года.
        for dose in _DOSE_RE.finditer(clause):
            if old := _PREVIOUS_DOSE.search(clause[: dose.start()]):
                times = [t for t in times if not (old.start("old") <= t.start < old.end("old"))]
    if (
        meds
        and context
        and not (
            context == "reply"
            or meds[0].start == 0
            or _LIST_PREFIX.fullmatch(clause[: meds[0].start])
            or rules["prescription_heading"].match(clause)
            or rules["taken_heading"].match(clause)
        )
    ):
        context = None
    if context == "reply":
        context = "actual"
    repeats = defaultdict(list)
    for position, left, right in split_series(clause, hits):
        repeats[position].append((left, right))
    facts = []
    seen = set()
    for index, hit in enumerate(hits + continued):
        term = hit.term
        negated, check_denial = _negation(clause, hits, index) if index < len(hits) else (False, False)
        uncertain = bool(rules["uncertainty"].search(clause) or re.search(r"\bможет быть\b", clause) or clause.endswith("?"))
        fields = {"negated": negated}
        action = None
        context_source = previous_meds[0] if continued and hit in continued else previous_source
        quote_start = context_source["start"] if context_source else start
        if term.fact_type == "medication":
            if rules["allergy_context"].search(clause[: hit.start]):
                continue
            fields, action = _medication_fields(clause, hit, meds, actions, author, negated, context, times)
        elif term.fact_type == "measurement":
            if context == "prescription" and term.calculation not in {None, "height", "weight", "bmi"}:
                continue
            right = hits[index + 1].start if index + 1 < len(hits) else len(clause)
            value = _measurement_fields(clause, hit, negated, times, right)
            if value is None:
                continue
            fields.update(value)
            if uncertain and "reference_status" in fields:
                fields["reference_status"] = "unknown"
        elif term.fact_type in {"symptom", "event"} and (
            conditional_event(clause[: hit.start], clause[hit.end :])
            or re.search(r"\bпри\s+(?:[а-я]+,\s*)?$", clause[:hit.start]) and (
                _DOSE_RE.search(clause[:hit.start]) or context == "prescription"
                or re.match(r"^[авпс]/[вкм]\b", clause)
            )
        ):
            uncertain = True
            fields.update(review_reason="meaning", quality_issue="condition")
        elif term.fact_type == "event":
            # Раздел плана, направление и список процедур не подтверждают проведения.
            before, after = clause[:hit.start], clause[hit.end:]
            outcome = re.search(r"\b(?:исход|итог|результат|заключение)\w*\s+$", before)
            if outcome and len(re.findall(r"[-–—]\s*\d+\b", after)) > 1:
                # Бланк с несколькими альтернативами не подтверждает выбор одной из них.
                continue
            if outcome:
                # В одной строке формы бывает несколько полей с названием
                # события. Цитата у них общая, второго утверждения нет.
                if any(
                    entry["code"] == term.code and entry["start"] == quote_start and entry["end"] == end
                    and entry.get("intent") in {None, "mention"} and entry["negated"] == negated
                    for entry in facts
                ):
                    continue
                fields.update(review_reason="meaning", quality_issue="action", _outcome=True)
                if term.code == "consultation":
                    fields["intent"] = "mention"
            elif re.search(r"\b(?:до|после)\s+(?:\w+\s+)?$", before):
                fields.update(intent="mention", review_reason="meaning", quality_issue="action")
            elif (
                context == "prescription"
                or re.search(r"\b(?:направлен[аоы]?|направление|направля\w*|показания)\s+на\s+$", before)
                or any(item.intent == "prescription" for item in actions)
            ):
                fields.update(intent="prescription", review_reason="meaning", quality_issue="action")
            elif (
                clause.endswith(":")
                or not actions and not negated and (
                    re.search(r"\bна\s+$", clause[:hit.start]) and not has_predicate(clause[:hit.start].rsplit(",", 1)[-1])
                    or author == "clinician" and not times and not has_predicate(clause)
                )
            ):
                fields.update(intent="mention", review_reason="meaning", quality_issue="action")
            elif actions:
                fields["intent"] = "actual"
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
        if quote_start < start:
            fields["evidence"] = [
                {"start": quote_start, "end": context_source["end"]},
                {"start": start, "end": end},
            ]
        base = {
            "fact_type": term.fact_type,
            "code": term.code,
            "label": term.label,
            "start": quote_start,
            "end": end,
            "author": author,
            "uncertain": uncertain,
            **_date_fields(clause, times, anchor, hit, action, bool(rules["history"].search(clause))),
        }
        # Сохраняем ключ уже существующего первого замера при добавлении повторов.
        # Повтор названия в одном заключении. Сохраняем разные даты и полярности.
        if term.calculation == "ecg" and term.code in seen and any(
            f["code"] == term.code and f["negated"] == negated and f.get("date") == base.get("date") for f in facts
        ):
            continue
        if term.fact_type == "measurement" and term.code in seen:
            base["measurement_position"] = start + hit.start
            fields["evidence"] = [{"start": start + hit.start, "end": start + right}]
        count = len(facts)
        _append_fact(facts, base, fields)
        if term.fact_type == "measurement":
            seen.update(item["code"] for item in facts[count:])
        if (
            term.fact_type != "measurement"
            or not repeats.get(hit.start)
            or negated
            or uncertain
            or "amount" not in fields
        ):
            continue
        for left, right in repeats[hit.start]:
            # Повтор наследует название и контекст. Число и единицу разбираем заново.
            if any(t.start < right and t.end > left for t in times):
                continue
            piece = clause[hit.start : hit.end] + clause[left:right]
            label = Match(term, 0, hit.end - hit.start)
            extra = _measurement_fields(piece, label, False, [], len(piece))
            if not extra or "amount" not in extra:
                continue
            span = {"start": start + left, "end": start + right}
            extra.update(
                **span,
                negated=False,
                measurement_position=span["start"],
                evidence=[{"start": start, "end": start + hit.end}, span],
            )
            if fields.get("dictionary_match"):
                extra.update(dictionary_match=True, review_reason="meaning")
            _append_fact(facts, base, extra)
    return facts


def _append_fact(facts: list[dict], base: dict, fields: dict):
    paired = next((name for name in ("diastolic", "qtc") if name in fields), None)
    second = fields.pop(paired) if paired else None
    facts.append({**base, **fields})
    if paired:
        target = next(t for t in _terms() if t.calculation == paired)
        facts.append({**facts[-1], "code": target.code, "label": target.label, "amount": second})


def _bmi_values(entries: list[dict], calculations: dict[str, Term]) -> dict | None:
    values = {}
    for fact in entries:
        kind = calculations[fact["code"]].calculation
        if (kind == "height" and fact.get("unit") not in {"м", "см"}) or (
            kind == "weight" and fact.get("unit") not in {"кг", "г"}
        ):
            return None
        factor = {"см": 0.01, "г": 0.001}.get(fact.get("unit"), 1)
        value = fact["amount"] * factor
        if kind in values and values[kind] != value:
            return None
        values[kind] = value
    height, weight = values.get("height", 0), values.get("weight", 0)
    if not (0.5 <= height <= 3 and 10 <= weight <= 700):
        return None
    return {"amount": round(weight / height**2, 1)}


def derive_bmi(facts: list[dict]) -> list[dict]:
    """Рассчитать ИМТ из измерений одного документа и сохранить обе цитаты."""
    calculations = {term.code: term for term in _terms() if term.calculation in {"height", "weight", "bmi"}}
    bmi = next(term for term in calculations.values() if term.calculation == "bmi")
    measurements = defaultdict(list)
    existing = {
        fact.get("date")
        for fact in facts
        if fact.get("code") == bmi.code and "amount" in fact and not fact.get("negated")
    }
    for fact in facts:
        if (
            fact.get("code") not in calculations
            or fact.get("date") in existing
            or fact.get("precision") not in {"day", "unknown"}
            or fact.get("negated")
            or fact.get("uncertain")
            or fact.get("review_reason")
            or fact.get("subject", "patient") != "patient"
            or fact.get("comparator")
            or "amount" not in fact
        ):
            continue
        measurements[(fact.get("date"), fact.get("author"))].append(fact)
    derived = []
    for (measured_on, _), entries in measurements.items():
        if not measured_on and len({fact.get("fragment_id") for fact in entries}) > 1:
            continue
        value = _bmi_values(entries, calculations)
        if value is None:
            continue
        evidence = [
            {key: item[key] for key in ("fragment_id", "start", "end") if key in item} for item in entries
        ]
        unique = [dict(items) for items in dict.fromkeys(tuple(item.items()) for item in evidence)]
        first = entries[0]
        last_end = (
            max(item["end"] for item in unique)
            if len({item.get("fragment_id") for item in unique}) == 1
            else first["end"]
        )
        derived.append(
            {
                **{
                    key: first[key]
                    for key in ("fragment_id", "date", "precision", "date_origin", "author", "start")
                    if key in first
                },
                "end": last_end,
                "fact_type": "measurement",
                "code": bmi.code,
                "label": bmi.label,
                "unit": bmi.unit,
                "negated": False,
                "uncertain": False,
                "derived": True,
                "evidence": unique,
                **value,
            }
        )
    return derived


@lru_cache
def observation_codes() -> frozenset[str]:
    # У прежних лабораторных показателей с заданной единицей уже есть ключи и решения врача.
    return frozenset(
        t.code
        for t in _terms()
        if t.code
        and (
            t.calculation
            in {
                "heart_rate",
                "pulse",
                "systolic",
                "diastolic",
                "qt",
                "qtc",
                "ecg",
                "bazett",
            }
            or (t.calculation == "lab" and not t.unit)
        )
    )


def derive_qtc(facts: list[dict]) -> list[dict]:
    """Рассчитать QTc по Базетту независимо от указанного в заключении QTc."""
    return bazett_results(facts, {term.calculation: term for term in _terms() if term.calculation})


def _mark_subject(facts: list[dict], header: tuple[int, int] | None):
    for fact in facts:
        fact.update(subject="unclear", review_reason="subject")
        if header:
            span = {"start": header[0], "end": header[1]}
            quotes = fact.setdefault("evidence", [{"start": fact["start"], "end": fact["end"]}])
            if span not in quotes:
                quotes.insert(0, span)


def _adjacent_code_title(text: str, prior: dict, first: dict) -> bool:
    """Расшифровка сразу за более точным кодом, без смены контекста."""
    code = prior.get("code") or ""
    category = first.get("code") or ""
    return (
        prior["fact_type"] == first["fact_type"] == "diagnosis"
        and "." in category and code != category and code.startswith(category)
        and prior["label"] == code and prior["end"] <= first["start"]
        and not text[prior["end"]:first["start"]].strip(". \t")
        and text[prior["start"]:prior["end"]].rstrip().endswith(code)
        and not prior.get("review_reason") and not first.get("review_reason")
        and all(prior.get(k) == first.get(k) for k in ("author", "date", "negated", "uncertain", "precision"))
    )


def extract(text: str, doc_date: date | None, doc_type: str) -> list[dict]:
    """Найти кандидатов с точными позициями цитат внутри переданного фрагмента."""
    if doc_type in {"informant_interview", "informant_record"}:
        default_author = "informant"
    elif doc_type == "interview_transcript":
        default_author = "patient"
    else:
        default_author = "clinician" if doc_type in _CLINICAL_TYPES else "unknown"
    facts = []
    offset = 0
    drug_question = False
    previous = []
    section = None
    header = study = None
    prior_person = None
    kinds = {t.code: t.calculation for t in _terms() if t.calculation}
    lines = study_lines(_fold(text))
    scopes = study_scopes(lines)
    for line_index, source_line in enumerate(lines):
        scope = scopes.get(line_index)
        skip = scope.skip if scope else 0
        usable = source_line[skip:]
        line = usable.strip()
        line_offset = offset + skip + len(usable) - len(usable.lstrip())
        offset += len(source_line)
        if not line or skip:
            prior_person = None
            previous = []
            section = None
            header = study = None
            drug_question = False
            if not line:
                continue
        if (
            doc_type == "interview_transcript" and line.endswith(",") and line_index + 1 < len(lines)
            and re.match(r"^\s*[^.:!?\n]{1,36}\?", lines[line_index + 1])
        ):
            previous = []
            prior_person = None
            continue
        if _DATE_HEADING.match(line):
            prior_person = None
            doc_date = next(
                (mention.value for mention in find_time_mentions(line, doc_date) if mention.value), doc_date
            )
            previous = []
            section = None
            header = study = None
            continue
        role, body = speaker(line)
        author = role or default_author
        if role:
            prior_person = None
        line_offset += len(line) - len(body)
        line = body
        cursor = 0
        replying = drug_question and author == "patient"
        drug_question = (
            author == "clinician" and line.endswith("?") and bool(_language()["drug_question"].search(line))
        )
        if _language()["prescription_heading"].match(line):
            section = "prescription"
        elif _language()["taken_heading"].match(line):
            section = "actual"
        elif re.match(r"^\s*[а-я][а-я\s-]{1,34}:\s*", line):
            section = None
        context = "reply" if replying else section
        # Разделитель табличных ячеек заменяем без изменения позиций цитат.
        if re.match(r"^[^;]{1,60};\s*[<>≤≥]?\d+(?:[.,]\d+)?\s*;[^;]+;\s*[\d<>≤≥]", line):
            line = line.replace(";", "|")
        if table := lab_header(line, line_offset):
            prior_person = None
            header = table
            previous = []
            continue
        if header and context != "prescription":
            rows = dated_lab_row(
                header,
                _matches(line),
                line,
                line_offset,
                offset,
                lines[line_index + 1 : line_index + 1 + len(header.dates)],
                author,
            )
            if rows is not None:
                if scope and scope.review:
                    _mark_subject(rows, scope.review)
                facts.extend(rows)
                previous = []
                continue
            if not re.fullmatch(r"[<>≤≥]?\s*\d+(?:[.,]\d+)?", line):
                header = None
        subject = "patient"
        for delimiter in [*boundaries(line), None]:
            if (
                delimiter
                and delimiter[0].startswith(",")
                and re.match(r"(?:через|спустя|затем|потом)\b", line[delimiter.end() :])
                and _language()["uncertainty"].search(line[cursor : delimiter.start()])
            ):
                continue
            limit = (
                delimiter.end()
                if delimiter
                and (delimiter[0] in {"?", "!"} or line.endswith(("рт. ст.", "рт.ст."), 0, delimiter.end()))
                else delimiter.start()
                if delimiter
                else len(line)
            )
            raw_clause = line[cursor:limit]
            clause = raw_clause.strip()
            start = line_offset + cursor + len(raw_clause) - len(raw_clause.lstrip())
            if (
                delimiter is None and line_index + 1 < len(lines)
                and source_line.endswith(("\r", "\n"))
                and line_index + 1 not in scopes
                and (extra := _continued_denial(clause, lines[line_index + 1])
                     or _continued_unit(clause, lines[line_index + 1]))
            ):
                clause = _fold(text[start : offset + extra])
                # Сохраняем исходные координаты остатка строки после переноса.
                following = lines[line_index + 1]
                if following[extra:].startswith(","):
                    extra += 1
                lines[line_index + 1] = " " * extra + following[extra:]
            if subject == "patient" or _language()["new_subject"].match(clause):
                subject = subject_of(clause, _author(clause, author))
            if subject == "other":
                previous = []
                study = None
            elif clause:
                previous = _read_clause(
                    clause, start, start + len(clause), doc_date, author, context, previous
                )
                study = study_context(study, clause, start, author, previous, kinds)
                # Реплики без подписей не доказывают, что говорит сам пациент.
                if (
                    doc_type == "interview_transcript" and not role and not _language()["first_person"].search(clause)
                    and (re.search(r"\b(?:вы|вас|вам|ваш\w*)\b", clause) or (
                        line_index + 1 < len(lines) and re.match(r"\s*нет\b", lines[line_index + 1])
                    ))
                ):
                    for item in previous:
                        item.update(review_reason="meaning", quality_issue="author", author="unknown")
                if needs_antecedent(clause, author, prior_person is not None):
                    _mark_subject(previous, prior_person)
                elif subject == "unclear" or (scope and scope.review):
                    _mark_subject(previous, scope.review if scope else None)
                if facts and previous and _adjacent_code_title(text, facts[-1], previous[0]):
                    # Оставляем точный код и обе части цитаты для проверки врачом.
                    facts[-1].update(end=previous.pop(0)["end"], review_reason="meaning", quality_issue="meaning")
                facts.extend(previous)
            if clause:
                prior_person = (start, start + len(clause)) if third_party_reference(clause) else None
            # В «у отца диабет, принимает ...» после запятой субъект не меняется.
            if delimiter and not delimiter[0].startswith(","):
                subject = "patient"
            cursor = delimiter.end() if delimiter else len(line)
    return sorted(
        facts + derive_bmi(facts) + derive_qtc(facts), key=lambda fact: (fact["start"], fact["end"])
    )
