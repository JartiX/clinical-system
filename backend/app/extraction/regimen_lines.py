"""Переносы доз, ступени схем и неизвестные позиции перечня."""

import re

from ..facts.medication import FREQUENCY as _FREQUENCY
from ..morphology import analyzer
from .dosage import _DOSE_LINK, _DOSE_RE, _REGIMEN_STEP, _format_dose
from .language import boundaries, has_predicate, speaker
from .language import language as _language
from .medication_actions import (
    _BEFORE_DOSE,
    _LIST_SEPARATOR,
    _MASKED_TIME,
    Action,
    _actions,
    _regimen_list_action,
)
from .term_matching import _matches

_POSITION_PREFIX = re.compile(r"[\s:•*–—-]*(?:\d{1,2}[).]\s*)?")
_THERAPY_PREFIX = re.compile(
    r"\s+(?:[а-я]+\s+){0,3}(?:терапи[юя]|лечени[ея]|препарат(?:ы|ов)?|лекарств[ао])\s*[-–—:]\s*"
)
_MEDICINE_ACTION = re.compile(r"(?:принима|пью|пьет|пил|назнач|пропис|рекоменд|продолж)")


def _literal_entry(clause: str, start: int):
    """Распознать самостоятельное название с собственными дозой и кратностью."""
    start = _POSITION_PREFIX.match(clause, start).end()
    if not (token := _BEFORE_DOSE.match(clause, start)) or token["word"].startswith("■"):
        return None
    dose = _DOSE_RE.match(clause, token.end())
    if not dose or not _format_dose(dose):
        return None
    after_dose = clause[dose.end():].lstrip()
    frequency = _FREQUENCY.match(after_dose)
    if not frequency or after_dose[frequency.end():].lstrip()[:1] not in {"", ";", ","}:
        return None
    return token.span("word")


def _literal_regimen_entries(clause: str, actions: list[Action]):
    """В перечне подтверждать неизвестную позицию только явным общим действием."""
    if not (action := _regimen_list_action(clause, actions)):
        return
    header = _THERAPY_PREFIX.match(clause, action.end)
    if not header and not _MEDICINE_ACTION.match(clause, action.start):
        return
    first = header.end() if header else action.end
    if not (entry := _literal_entry(clause, first)):
        return
    entries = [entry]
    entries.extend(
        candidate
        for mark in _LIST_SEPARATOR.finditer(clause, entry[1])
        if (candidate := _literal_entry(clause, mark.end()))
    )
    yield from (span for span in entries if not analyzer().word_is_known(clause[slice(*span)]))


def _continues_regimen_list(left: str, right: str) -> bool:
    """Точка с запятой внутри явно начатого перечня не обрывает общее действие."""
    if not _DOSE_RE.search(left) or not any(_literal_regimen_entries(left, _actions(left))):
        return False
    right = right.lstrip()
    boundary = next(boundaries(right), None)
    fragment = right[:boundary.start()] if boundary else right
    return bool(
        (_literal_entry(fragment, 0) or _DOSE_RE.search(fragment) and any(
            hit.term.fact_type == "medication" for hit in _matches(fragment)
        ))
        and not has_predicate(fragment)
        and not _language()["new_subject"].match(fragment)
        and not speaker(fragment)[0]
    )


def _wrapped_dose_step(left: str, right: str) -> bool:
    """Доза после перехода относится к той же позиции, если нового названия или действия нет."""
    right = right.lstrip()
    step = _REGIMEN_STEP.match(right)
    if not (_MASKED_TIME.match(right) or step and _DOSE_RE.match(right, step.end())):
        return False
    boundary = next(boundaries(right), None)
    right = right[:boundary.start()] if boundary else right
    return bool(
        _DOSE_RE.search(left)
        and any(hit.term.fact_type == "medication" for hit in _matches(left))
        and not has_predicate(right)
        and not any(hit.term.fact_type == "medication" for hit in _matches(right))
    )


def _wrapped_regimen(left: str, right: str) -> bool:
    """Распознать разрыв внутри дозы, режима или перечня с общим действием."""
    if not left or not right or left.endswith(("!", "?", ":")) or speaker(right)[0]:
        return False
    if left.endswith(";"):
        return _continues_regimen_list(left[:-1], right)
    if left.endswith(".") and any(mark.end() == len(left) for mark in boundaries(left)):
        return False
    # Не склеиваем самостоятельные предложения и реплики, даже в одной строке бланка.
    beginning = next(boundaries(right), None)
    right = right[:beginning.start()] if beginning else right
    if not right or "?" in right or (beginning and "?" in beginning[0]):
        return False
    if left[-1].isdigit():
        joined = left + " " + right
        if any(m.start() < len(left) < m.end() for pattern in (_FREQUENCY, _DOSE_RE) for m in pattern.finditer(joined)):
            return True
    if _DOSE_RE.search(left):
        if (
            _FREQUENCY.match(right) and not has_predicate(right)
            and not any(hit.term.fact_type == "medication" for hit in _matches(right))
        ):
            return True
        if _wrapped_dose_step(left, right):
            return True
    dose_prefix = _DOSE_LINK.match(right)
    if (
        _DOSE_RE.match(right, dose_prefix.end())
        and not any(hit.term.fact_type == "medication" for hit in _matches(right))
        and not has_predicate(right)
    ):
        if any(hit.term.fact_type == "medication" and hit.end == len(left) for hit in _matches(left)):
            return True
        joined = left + " " + right
        return any(end == len(left) for _, end in _literal_regimen_entries(joined, _actions(joined)))
    if not left.endswith(",") and not left[-1].isalpha():
        return False
    actions = _actions(left, [])
    if not actions or (actions[-1].end != len(left) and not left.endswith(",")):
        return False
    if has_predicate(right) or _language()["new_subject"].match(right):
        return False
    return any(hit.term.fact_type == "medication" for hit in _matches(right))
