"""Проверка названий, числовых значений и свойств кандидата по его цитате."""

import re
from itertools import pairwise

from ..facts.medication import FREQUENCY as _FREQUENCY
from ..facts.schema import Fields
from ..morphology import analyzer
from .catalog import Term, terms
from .dates import find_time_mentions
from .dosage import _DOSE_RE, _dose
from .language import language as _language
from .language import speaker, temporal_boundary
from .medication_actions import _actions, _medication_fields
from .model_context import Assertion, has_negation, quoted_frequency, supported_action
from .negation import _LIST, _negated
from .term_matching import Match, _fold, _matches, normalize_candidate
from .term_text import term_name, valid_unit


def _catalog():
    return {(term.fact_type, term.label): term.code for term in terms()}


def _terms_for_alias(kind, label):
    return [term for term in terms() if term.fact_type == kind and term.label == label]


def _denied_pain(literal: str, quote: str) -> str:
    """Выделить название жалобы только из прямого «у меня … не болит», сохранив отрицание в цитате."""
    _, body = speaker(_fold(quote))
    phrase = _fold(literal)
    if body.strip(" .") not in {phrase, "у меня " + phrase}:
        raise ValueError()
    words = phrase.split()
    if len(words) != 3 or words[1] != "не" or words[2] not in {"болит", "болят"}:
        raise ValueError()
    noun = analyzer().parse(words[0])[0].tag
    if noun.POS != "NOUN" or "nomn" not in noun or noun.animacy != "inan":
        raise ValueError()
    return f"{words[0]} {words[2]}"


def _check_measurement(fields, terms, text, dates):
    if fields.amount is None:
        if not fields.negated or fields.unit is not None:
            raise ValueError()
        return
    if fields.negated:
        raise ValueError()
    # Исключаем числа из названия шкалы, даты, предельные значения и дроби.
    for index, term in enumerate(terms):
        if term.term.fact_type != "measurement" or term.term.code != fields.code:
            continue
        end = terms[index + 1].start if index + 1 < len(terms) else len(text)
        numbers = [
            match
            for match in re.finditer(r"(?<![\w.,/])\d+(?:[.,]\d+)?(?!\d|[.,/]\d)", text[term.end : end])
            if not any(d.start < term.end + match.end() and term.end + match.start() < d.end for d in dates)
        ]
        if len(numbers) != 1 or float(numbers[0][0].replace(",", ".")) != fields.amount:
            continue
        prefix = text[term.end : term.end + numbers[0].start()]
        if re.search(r"(?:[<>≤≥+−]|\bна|\bменее|\bболее|\bменьше|\bбольше)\s*$", prefix):
            continue
        unit = term.term.unit_pattern
        found = unit.match(text, term.end + numbers[0].end()) if unit else None
        if fields.unit is None or (found and found[0].strip() == _fold(fields.unit)):
            return
    raise ValueError()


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
    if (
        not isinstance(literal, str)
        or term_name(literal) != literal
        or fields.fact_type == "diagnosis"
        or _matches(_fold(literal))
        or _actions(_fold(literal))
        or _DOSE_RE.search(_fold(literal))
    ):
        raise ValueError()
    text = _fold(quote)
    pattern = re.escape(literal if exact else _fold(literal))
    matches = list(re.finditer(r"(?<!\w)" + pattern + r"(?!\w)", quote if exact else text))
    if len(matches) != 1 or (not linked and ("\n" in quote or "?" in quote)):
        raise ValueError()
    pos = matches[0]
    if any(item.start < pos.end() and item.end > pos.start() for item in existing):
        raise ValueError()
    unit = None
    if fields.fact_type == "measurement":
        if fields.amount is None or not fields.unit or not valid_unit(fields.unit) or fields.negated:
            raise ValueError()
        unit = re.compile(r"\s*" + re.escape(_fold(fields.unit)) + r"(?![\w/²³^]|\s*[/^])")
        # Число и единица обязаны следовать за именно этим названием.
        amount = re.match(
            r"(?:\s*[:=]\s*|\s+[—–-]\s+|\s*)(\d+(?:[.,]\d+)?)\s*"
            + re.escape(_fold(fields.unit))
            + r"(?![\w/²³^]|\s*[/^])",
            text[pos.end() :],
        )
        if not amount or float(amount[1].replace(",", ".")) != fields.amount:
            raise ValueError()
    if (
        fields.fact_type == "event" and fields.intent not in {None, "mention"}
        and (fields.intent != "prescription" or not any(a.intent == "prescription" for a in _actions(text)))
    ):
        raise ValueError()
    return Match(Term(fields.fact_type, None, literal, unit_pattern=unit), pos.start(), pos.end())


def _literal_medication(fields, text, literal, matches, dates):
    """Проверить связь действия и дозы именно с найденным названием препарата."""
    meds = [hit for hit in matches if hit.term.fact_type == "medication"]
    actions = _actions(text, meds)
    if _language()["allergy_context"].search(text):
        raise ValueError()
    local, action = _medication_fields(
        text,
        literal,
        meds,
        actions,
        fields.author,
        _negated(text, meds, meds.index(literal)),
        None,
        dates,
    )
    if fields.action not in {None, "mention"} and (
        action is None
        or fields.action != local["action"]
        or (fields.intent and fields.intent != local["intent"])
    ):
        raise ValueError()
    if fields.negated != local["negated"]:
        raise ValueError()
    shared = (
        action
        and len(meds) > 1
        and len(actions) == 1
        and (action.end <= meds[0].start or action.start >= meds[-1].end)
        and fields.action not in {None, "mention"}
    )
    if shared:
        # Общее действие допустимо для перечисления, но не для выбора или другого сказуемого.
        between = [_DOSE_RE.sub(" ", text[left.end : right.start]) for left, right in pairwise(meds)]
        if any(not _LIST.fullmatch(part) or re.search(r"\b(?:или|либо)\b", part) for part in between):
            raise ValueError()
        tail = text[max(meds[-1].end, action.end) :]
        if any(analyzer().parse(word)[0].tag.POS in {"VERB", "INFN"} for word in re.findall(r"[а-я]+", tail)):
            raise ValueError()
    return local, bool(shared)


def validate_attributes(
    fields: Fields,
    quote: str,
    precision: str,
    anchor,
    context: list[dict],
    assertion: Assertion | None = None,
    frequency: str | None = None,
    novel: str | None = None,
    alias: str | None = None,
    scope: str | None = None,
    action_evidence: str | None = None,
) -> dict:
    """Проверить опорные значения и явные противоречия без требования распознать каждую фразу правилами."""
    kind = fields.fact_type
    code, label = normalize_candidate(kind, fields.label)
    text = _fold(quote)
    terms = _matches(text)
    literal = None
    alias_target = None
    if action_evidence is not None:
        if not (
            kind == "medication"
            and scope
            and fields.action in {"taking", "not_taking", "stop", "start", "change"}
            and fields.intent in {None, "actual"}
            and isinstance(action_evidence, str)
            and 2 <= len(action_evidence) <= 140
            and quote.count(action_evidence) == 1
        ):
            raise ValueError()
        if (assertion and _fold(action_evidence) not in assertion.text) or not re.search(
            r"(?<!\w)" + re.escape(action_evidence) + r"(?!\w)", quote
        ):
            raise ValueError()
        if not supported_action(fields.action, action_evidence, assertion.text if assertion else text):
            raise ValueError()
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
            or has_negation(quote) != fields.negated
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
            _fold(novel) != _fold(fields.label)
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
            if _fold(novel) not in text or denied in {f"{_fold(novel)} не болит", f"{_fold(novel)} не болят"}:
                symptom = _denied_pain(denied, quote)
                if _fold(novel) not in {symptom, denied.split()[0]}:
                    raise ValueError()
                novel = denied
        literal = _literal_term(
            fields,
            quote,
            novel,
            terms,
            linked=assertion is not None,
            exact=alias_target is not None,
        )
        terms = sorted([*terms, literal], key=lambda hit: hit.start)
        if (
            kind in {"symptom", "event"}
            and not assertion
            and not fields.negated
            and _negated(text, terms, terms.index(literal))
        ):
            raise ValueError()
        code = None
        label = novel = quote[literal.start : literal.end]
        if has_negation(novel):
            if kind != "symptom" or alias_target or assertion or scope != "denied" or not fields.negated:
                raise ValueError()
            label = _denied_pain(novel, quote)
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
        if (terms or kind in {"medication", "measurement", "diagnosis"}) and not any(
            t.term.fact_type == kind and t.term.code == code for t in terms
        ):
            raise ValueError()
    if assertion:
        text = assertion.text
        context = [item for item in context if item["end"] > assertion.start]
    if kind != "medication" and (fields.dose is not None or fields.action is not None):
        raise ValueError()
    if kind not in {"medication", "event"} and fields.intent is not None:
        raise ValueError()
    if kind != "measurement" and (fields.amount is not None or fields.unit is not None):
        raise ValueError()
    if fields.reason is not None and (
        not fields.reason or not re.search(r"(?<!\w)" + re.escape(_fold(fields.reason)) + r"(?!\w)", text)
    ):
        raise ValueError()

    related = [item for item in context if item["fact_type"] == kind and item.get("code") == code]
    details = {}
    if kind == "medication":
        if (
            (fields.intent == "prescription" or fields.action == "prescribed")
            and not any(item.get("intent") == "prescription" for item in related)
            and not any(action.intent == "prescription" for action in _actions(text))
        ):
            raise ValueError()
        fields.action = fields.action or "mention"
        intent = {
            "taking": "actual",
            "not_taking": "actual",
            "prescribed": "prescription",
            "mention": "mention",
        }
        if fields.action in intent:
            if fields.intent and fields.intent != intent[fields.action]:
                raise ValueError()
            fields.intent = intent[fields.action]
        elif fields.intent not in {"actual", "prescription"}:
            raise ValueError()
        if fields.action == "not_taking":
            fields.negated = True
        if fields.action == "taking" and fields.negated:
            raise ValueError()
        if fields.action != "mention" and not assertion:
            # Перечень препаратов и доз сам по себе не доказывает назначения или приёма.
            remainder = text
            for term in reversed(terms):
                remainder = remainder[: term.start] + " " + remainder[term.end :]
            for item in related:
                if dose_text := item.get("dose_text"):
                    remainder = remainder.replace(_fold(dose_text), " ")
            _, remainder = speaker(remainder)
            if isinstance(frequency, str):
                remainder = remainder.replace(_fold(frequency), " ")
            remainder = _FREQUENCY.sub(" ", remainder)
            if not re.search(r"[а-яa-z]{3,}", remainder):
                raise ValueError()
    dates = find_time_mentions(
        text,
        anchor,
        prefer_future=fields.intent == "prescription",
        narrative_anchor=assertion.narrative_anchor if assertion else None,
    )
    literal_medication, shared_action = (
        _literal_medication(fields, text, literal, terms, dates)
        if literal and kind == "medication" and not assertion
        else (None, False)
    )
    if frequency is not None:
        if kind not in {"medication", "symptom", "event"}:
            raise ValueError()
        details["frequency"] = quoted_frequency(
            frequency, text, [literal] if shared_action else terms, scope, kind
        )
    if fields.dose is not None:
        dosage = literal_medication if literal_medication is not None else _dose(text, 0, len(text), dates)
        if not dosage.get("dose") or _fold(fields.dose) != dosage.get("dose_text"):
            raise ValueError()
        if assertion and len(list(_DOSE_RE.finditer(text))) != 1:
            raise ValueError()
        fields.dose = dosage["dose"]
        details.update({key: dosage[key] for key in ("dose", "dose_text", "prior_dose", "strength") if key in dosage})
    if kind == "measurement" and not literal:
        fields.code = code
        _check_measurement(fields, terms, text, dates)
    if (
        novel is None
        and not assertion
        and terms
        and not related
        and (kind != "measurement" or fields.negated)
    ):
        raise ValueError()
    # Число может относиться к другому анализу, дате или предыдущей дозе.
    # Сопоставляем весь набор свойств с одним упоминанием, включая окружающее отрицание.
    compatible = [
        item
        for item in related
        if fields.negated == item.get("negated", False)
        and (fields.uncertain or not item.get("uncertain"))
        and (
            fields.dose is None
            or fields.dose == item.get("dose")
            or (
                not item.get("dose")
                and sum(t.term.fact_type == kind for t in terms) == 1
                and len(list(_DOSE_RE.finditer(text))) == 1
            )
        )
        and (frequency is None or not item.get("frequency") or details["frequency"] == item["frequency"])
        and (fields.amount is None or fields.amount == item.get("amount"))
        and (fields.unit is None or fields.unit == item.get("unit"))
        and (
            fields.date is None
            or item.get("date_origin") != "text"
            or fields.date.isoformat() == item["date"]
        )
        and (item.get("action") in {None, "mention"} or fields.action == item["action"])
        and (item.get("intent") in {None, "mention"} or fields.intent == item["intent"])
        and not item.get("comparator")
    ]
    if related and not compatible:
        # Расхождение в смысле — повод показать две версии одной цитаты. Менять
        # назначение, диагноз, число или роль в таком предложении нельзя.
        if not (scope and len(related) == 1 and not assertion and not fields.uncertain):
            raise ValueError()
        local = related[0]
        if (
            fields.author != local["author"]
            or fields.negated == local.get("negated", False)
            or (fields.dose and fields.dose != local.get("dose"))
            or (fields.date and fields.date.isoformat() != local.get("date"))
            or any((fields.reason, frequency))
            or local.get("uncertain")
        ):
            raise ValueError()
        if kind == "medication":
            if {fields.action, local.get("action")} != {"taking", "not_taking"}:
                raise ValueError()
        elif kind not in {"symptom", "event"}:
            raise ValueError()
        details["_polarity_start"] = local["start"]

    result = fields.model_dump(mode="json", exclude_none=True)
    result.update(details)
    if novel is not None:
        # Отрицательное высказывание служит якорем цитаты, предлагать его для словаря нельзя.
        result["term_candidate" if label == novel else "term_literal"] = novel
        result["review_reason"] = "meaning"
    if alias_target is not None:
        result["alias_candidate"] = alias_target
    if assertion:
        result["_assertion_start"] = assertion.start
    if not related or assertion:
        # Пересказ с точной цитатой всё ещё может ошибочно интерпретировать слова пациента.
        result["review_reason"] = "meaning"
    result.update(code=code, label=label, precision=precision)
    if fields.date:
        if len(dates) != 1 or dates[0].value != fields.date or dates[0].precision != precision:
            raise ValueError()
        if not assertion and any(
            temporal_boundary(text, term.start) > dates[0].start
            for term in terms if term is literal or (term.term.fact_type == kind and term.term.code == code)
        ):
            raise ValueError()
        result["date_origin"] = "text"
        if dates[0].approximate:
            result["date_approximate"] = True
    elif precision != "unknown":
        raise ValueError()
    if len(compatible) == 1:
        item = compatible[0]
        if (
            kind == "medication"
            and item.get("action") == "mention"
            and fields.action != "mention"
            and not assertion
            and not action_evidence
        ):
            raise ValueError()
        if any(result.get(key) and not item.get(key) for key in ("dose", "frequency", "reason", "date")):
            result["review_reason"] = "meaning"
            if fields.action == item.get("action") and fields.author == item.get("author"):
                result["_enrich_start"] = item["start"]
        if item.get("action") == "mention" and fields.action != "mention":
            result["review_reason"] = "meaning"
            if action_evidence and item["author"] == fields.author:
                result["_interpret_start"] = item["start"]
    return result
