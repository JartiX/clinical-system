"""Разрешение названия, синонима и опорного вхождения в исходной цитате."""

import re
from dataclasses import dataclass

from ..facts.schema import Fields
from ..morphology import analyzer
from .catalog import Term, terms
from .event_intent import _event_action, prospective_action
from .language import speaker
from .medication_actions import _actions
from .model_context import has_negation
from .negation import _negated, reaction_span
from .reading_evidence import verified_reading_unit
from .term_discovery import exact_term, is_concept_name
from .term_matching import Match, _fold, _matches, normalize_candidate


def _catalog():
    return {(term.fact_type, term.label): term.code for term in terms()}


def _terms_for_alias(kind, label):
    return [term for term in terms() if term.fact_type == kind and term.label == label]


def _same_word_forms(literal: str, label: str) -> bool:
    """Допустима только флексия известных имён и определений на тех же позициях."""
    original, proposed = _fold(literal), _fold(label)
    tokens = r"[а-я]+|[^а-я]+"
    words = re.findall(tokens, original)
    normalized = re.findall(tokens, proposed)
    if len(words) != len(normalized) or _matches(proposed):
        return False
    for left, right in zip(words, normalized, strict=True):
        if left == right:
            continue
        if not (re.fullmatch("[а-я]+", left) and re.fullmatch("[а-я]+", right)):
            return False
        a, b = analyzer().parse(left)[0], analyzer().parse(right)[0]
        if not a.is_known or not b.is_known or a.normal_form != b.normal_form:
            return False
        if a.tag.POS not in {"NOUN", "ADJF", "PRTF"} or a.tag.POS != b.tag.POS:
            return False
        if a.tag.POS == "PRTF" and (a.tag.tense, a.tag.voice) != (b.tag.tense, b.tag.voice):
            return False
    return True


def _incomplete_description(literal: str) -> bool:
    """Глагольное описание нуждается в проверке. Одно обстоятельство не называет признак."""
    words = re.findall(r"[а-яa-z]+", _fold(literal))
    forms = [analyzer().parse(word)[0] for word in words]
    if any(not form.is_known or form.tag.POS == "NOUN" for form in forms):
        return False
    if not any(f.tag.POS in {"VERB", "INFN", "GRND", "ADJF", "ADJS", "PRTF", "PRTS", "PRED"} for f in forms):
        raise ValueError()
    return True


def _denied_predicate(literal: str, quote: str) -> str:
    """Отделить частицу от простого сказуемого, сохранив в источнике полное отрицание."""
    _, body = speaker(_fold(quote))
    phrase = _fold(literal)
    if body.strip(" .") not in {phrase, "у меня " + phrase}:
        raise ValueError()
    words = phrase.split()
    if len(words) != 3 or words[1] != "не":
        raise ValueError()
    noun = analyzer().parse(words[0])[0].tag
    predicate = analyzer().parse(words[2])[0].tag
    if (
        noun.POS != "NOUN" or "nomn" not in noun or noun.animacy != "inan"
        or predicate.POS != "VERB" or predicate.person != "3per" or predicate.tense != "pres"
        or predicate.number != noun.number
    ):
        raise ValueError()
    return f"{words[0]} {words[2]}"


def _literal_term(
    fields: Fields,
    quote: str,
    literal: str,
    existing: list[Match],
    *,
    linked: bool,
    exact: bool,
) -> Match:
    """Незнакомые формулировки остаются некодированными предложениями внутри карты."""
    if fields.fact_type == "diagnosis":
        raise ValueError()
    if fields.fact_type in {"measurement", "medication"} and not is_concept_name(literal, fields.fact_type):
        raise ValueError()
    text = _fold(quote)
    if fields.fact_type == "event" and not exact and re.fullmatch(r'[^«»]*«[^«»]+»', literal):
        # Кавычки в дословном описании не являются частью словарного названия.
        unquote = str.maketrans("", "", "«»")
        exact_term(literal.translate(unquote), quote.translate(unquote))
        if quote.count(literal) != 1:
            raise ValueError()
        left = quote.index(literal)
        right = left + len(literal)
    else:
        left, right = exact_term(literal, quote, exact=exact)
    if not linked and ("\n" in quote or "?" in quote):
        raise ValueError()
    if any(item.start < right and item.end > left for item in existing):
        raise ValueError()
    unit = None
    if fields.fact_type == "measurement":
        if fields.negated:
            raise ValueError()
        unit = verified_reading_unit(quote, left, right, fields.amount, fields.unit)
    if fields.fact_type == "event" and fields.intent not in {None, "mention"}:
        if fields.intent == "actual" and prospective_action(text[:left], text[left:right]):
            fields.intent = "mention"
            return Match(Term(fields.fact_type, None, literal), left, right)
        markers = _actions(text)
        intent = _event_action(text[:left], text[left:right], text[right:], markers)
        if fields.negated and fields.intent == "actual" and _denied_event(literal):
            # Факт отрицания действия в прошлом, даже когда глагол стоит после дополнения.
            if intent == "prescription":
                raise ValueError()
        elif intent != fields.intent and not (
            fields.intent == "prescription" and any(a.intent == "prescription" for a in markers)
        ):
            raise ValueError()
    return Match(Term(fields.fact_type, None, literal, unit_pattern=unit), left, right)


def _denied_event(literal: str) -> bool:
    """Проверить, что частица отрицает единственное действие в прошлом."""
    words = literal.split()
    if len(words) < 3 or words.count("не") != 1 or has_negation(" ".join(w for w in words if w != "не")):
        return False
    i = words.index("не")
    if i + 1 == len(words):
        return False
    tags = [analyzer().parse(word)[0].tag for word in words]
    if tags[i + 1].POS != "VERB" or tags[i + 1].tense != "past":
        return False
    return any(t.POS == "NOUN" for t in tags) and not any(
        t.POS in {"VERB", "INFN", "PRTS", "CONJ"} for j, t in enumerate(tags) if j != i + 1
    )


@dataclass(frozen=True)
class Concept:
    code: str | None
    label: str
    terms: list[Match]
    literal: Match | None
    phrase: str | None
    alias: dict | None
    incomplete: bool = False


def resolve_concept(fields, quote, assertion, novel, alias, scope, measured):
    kind = fields.fact_type
    code, label = normalize_candidate(kind, fields.label)
    text = _fold(quote)
    terms = _matches(text)
    literal = None
    alias_target = None
    incomplete = False
    if alias is not None:
        targets = _terms_for_alias(kind, fields.label)
        if (
            novel is not None
            or kind == "diagnosis"
            or fields.code is not None
            or len(targets) != 1
            or scope in {None, "unclear"}
            or not isinstance(alias, str)
            or any(char.isdecimal() for char in alias)
        ):
            raise ValueError()
        alias_target = {
            "phrase": alias,
            "code": targets[0].code,
            "label": targets[0].label,
        }
        novel = alias
    if novel is not None:
        if kind in {"symptom", "event"} and scope is None:
            raise ValueError()
        if alias_target is None and (
            (_fold(novel) != _fold(fields.label) and (
                kind not in {"symptom", "event"} or not _same_word_forms(novel, fields.label)
            ))
            or code
            or (kind, label) in _catalog()
            or fields.code is not None
        ):
            raise ValueError()
        # Отрицание может быть вынесено в атрибут. Нужна точная исходная фраза.
        if (
            kind == "symptom" and fields.negated and scope == "denied" and not assertion
            and not alias_target
        ):
            _, body = speaker(_fold(quote))
            denied = body.strip(" .").removeprefix("у меня ")
            # Иногда возвращается только название части тела без самого признака.
            if _fold(novel) not in text or re.fullmatch(re.escape(_fold(novel)) + r" не \w+", denied):
                symptom = _denied_predicate(denied, quote)
                if _fold(novel) not in {symptom, denied.split()[0]}:
                    raise ValueError()
                novel = denied
        if kind in {"symptom", "event"}:
            incomplete = _incomplete_description(novel)
            if incomplete and alias_target:
                raise ValueError()
        literal = _literal_term(
            fields,
            quote,
            novel,
            terms,
            linked=assertion is not None,
            exact=alias_target is not None,
        )
        terms = sorted([*terms, literal], key=lambda hit: hit.start)
        if alias_target:
            span = reaction_span(text, literal)
            if has_negation(text[slice(*span)] if span else text) != fields.negated:
                raise ValueError()
        if (
            kind in {"symptom", "event"}
            and not assertion
            and not fields.negated
            and _negated(text, terms, terms.index(literal))
        ):
            raise ValueError()
        code = None
        label = novel = quote[literal.start : literal.end]
        if kind == "event" and "«" in novel:
            incomplete = True
        if has_negation(novel):
            if alias_target or assertion or scope != "denied" or not fields.negated:
                raise ValueError()
            if kind == "symptom":
                label = _denied_predicate(novel, quote)
            elif kind == "event" and _denied_event(novel):
                # Отрицание меняет падеж дополнения. Сохраняем исходную фразу целиком.
                incomplete = True
            else:
                raise ValueError()
        if (
            alias_target
            and kind == "measurement"
            and targets[0].unit_pattern
            and not targets[0].unit_pattern.fullmatch(_fold(fields.unit))
        ):
            raise ValueError()
    else:
        if (kind, label) not in _catalog() or (fields.code is not None and fields.code != code):
            raise ValueError()
        if not measured and (terms or kind in {"medication", "measurement", "diagnosis"}) and not any(
            t.term.fact_type == kind and t.term.code == code for t in terms
        ):
            raise ValueError()
    if fields.negated and not assertion and kind in {"symptom", "event"}:
        targets = [literal] if literal else [t for t in terms if t.term.fact_type == kind and t.term.code == code]
        if targets and all(
            (span := reaction_span(text, hit)) and not has_negation(text[slice(*span)])
            and not _negated(text, terms, terms.index(hit)) for hit in targets
        ):
            raise ValueError()
    return Concept(code, label, terms, literal, novel, alias_target, incomplete)
