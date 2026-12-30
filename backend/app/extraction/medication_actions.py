"""Связь препарата с действием, временем и контекстом перечня."""

import re
from dataclasses import dataclass

from ..facts.medication import FREQUENCY as _FREQUENCY
from ..morphology import analyzer
from .dates import NUMBER, TimeMention, parse_number
from .dosage import (
    _COMPACT_DOSE,
    _DOSE_RE,
    _HALF_OF_PRESCRIPTION,
    _ORAL_FORM,
    _STRENGTH,
    _dose,
    _preceding_dose,
    _schedule,
)
from .language import _END_INTAKE, _PAST_INTAKE, boundaries, has_predicate, speaker
from .language import language as _language
from .term_matching import Match, _distance, _matches

_DURATION = re.compile(
    rf"(?<![\w.,/])(?P<duration>{NUMBER})\s+(?P<unit>день|дн(?:я|ей)|сут(?:ки|ок)|недел(?:ю|и|ь))(?!\w|\s+назад)"
)
_SINGLE_DURATION = re.compile(r"\bна\s+(день|сутки|неделю)\b")
_REASON = re.compile(r"\b(?:из[- ]за|по\s+причине|в\s+связи\s+с|так\s+как|потому\s+что)\s+(.+)")
_CONTINUE_PLAN = re.compile(r"\bпродолж(?:ить|ать)\b(?:\s+(?:прием|принимать)\b)?")
_SELF_ACTION = re.compile(r"\b(?:самостоятельно|сам[аи]?)\b|^\s*(?:пациент(?:ка)?|больн(?:ой|ая))\b")


@dataclass(frozen=True)
class Action:
    action: str
    intent: str
    start: int
    end: int


_FORM_NAME = r"(?:т|табл?|капс?|р-р)\b\.?"
_FORM_PREFIX = re.compile(rf"[\s:_-]*(?:{_FORM_NAME}\s*)?")
_NEXT_FORM = re.compile(
    rf"(?:\+|(?<!\w)(?:{_FORM_NAME}|(?:{_ORAL_FORM.pattern})(?!\w)))\s*"
    r"(?P<name>■+|[а-яa-z][\w-]{2,})\s*\[?\s*(?=\d)"
)


def _med_list(text: str) -> bool:
    """Между действием и названием допустимы только позиции того же перечня."""
    if _FORM_PREFIX.fullmatch(text.lstrip(" \t•0123456789.)-–—")):
        return True
    if not (_DOSE_RE.search(text) or _COMPACT_DOSE.search(text)):
        return False
    return bool(
        re.search(r"(?:,|\bи)\s*(?:т(?:абл?)?\.?\s*)?$", text)
        and not any(
            analyzer().word_is_known(word) and has_predicate(word)
            for word in re.findall(r"\b[а-я]+\b", text)
        )
        and not _language()["negation_before"].search(text)
        and not _language()["uncertainty"].search(text)
    )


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
    before_name = _preceding_dose(clause, previous_end, hit.start, first=index == 0)
    following_start = meds[index + 1].start if index + 1 < len(meds) else len(clause)
    if index + 1 < len(meds):
        next_dose = _preceding_dose(clause, hit.end, following_start, first=False)
        if next_dose is not None:
            following_start = next_dose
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
        if re.match(r"■+\s+по\s+\d", tail) and re.search(r"\bс\s+■+\s+по\s+\d", prefix):
            continue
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

    for form in _NEXT_FORM.finditer(clause, hit.end, following_start):
        # При пропущенной запятой новую позицию выдают обозначение формы,
        # самостоятельное название (в том числе скрытое) и следующее число.
        if not _FREQUENCY.fullmatch(form["name"]) and _DOSE_RE.match(clause, form.end(), following_start):
            following_start = form.start()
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
    if action is None and len(actions) == 1 and actions[0].action in {"taking", "prescribed"}:
        shared = actions[0]
        if shared.end < hit.start and _med_list(clause[shared.end:before_name if before_name is not None else hit.start]):
            action = shared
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
    if not dosage and before_name is not None:
        dosage = _dose(clause, before_name, hit.start, times)
    fields.update(dosage)
    if strength := _STRENGTH.search(clause, hit.end, following_start):
        fields["strength"] = strength[0]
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
    _schedule(fields, portion, times, hit.end)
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


def _list_heading(line: str) -> tuple[str, int] | None:
    """Вернуть назначение перечня и конец явного заголовка в исходной строке."""
    for kind, field in (("actual", "taken_heading"), ("prescription", "prescription_heading")):
        if match := _language()[field].match(line):
            return kind, match.end()
    if title := re.match(r"план\s+[а-я]+(?:\s*\([^)]*\))*", line):
        tail = line[title.end():]
        if re.match(r"\s*(?:[:.\d]|$)", tail) or _FORM_PREFIX.match(tail)[0].strip():
            return "prescription", title.end()
    if ":" in line:
        head = line.partition(":")[0]
        actions = _actions(head, [])
        if len(actions) == 1 and actions[0].action in {"taking", "prescribed"} and not re.search(
            r"\bне\b", head
        ) and not _language()["uncertainty"].search(head):
            return actions[0].intent, len(head) + 1
    return None


def _list_continuation(clause: str) -> str | None:
    """Указанный в начале списка приём распространяется на следующую позицию после точки с запятой."""
    if not (_DOSE_RE.search(clause) or _COMPACT_DOSE.search(clause)):
        return None
    actions = _actions(clause)
    if len(actions) != 1 or actions[0].action not in {"taking", "prescribed"}:
        return None
    if re.search(r"\bне\b", clause) or _language()["uncertainty"].search(clause):
        return None
    return actions[0].intent


def _wrapped_regimen(left: str, right: str) -> bool:
    """Распознать разрыв внутри дозы, режима или перечня с общим действием."""
    if not left or not right or left.endswith((".", "!", "?", ":", ";")) or speaker(right)[0]:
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
    if _DOSE_RE.search(left) and _FREQUENCY.match(right):
        return True
    if not left.endswith(",") and not left[-1].isalpha():
        return False
    actions = _actions(left, [])
    if not actions or (actions[-1].end != len(left) and not left.endswith(",")):
        return False
    if has_predicate(right) or _language()["new_subject"].match(right):
        return False
    return any(hit.term.fact_type == "medication" for hit in _matches(right))
