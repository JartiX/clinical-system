"""Связь препарата с действием, временем и контекстом перечня."""

import re
from dataclasses import dataclass

from ..facts.medication import FREQUENCY as _FREQUENCY
from ..morphology import analyzer
from .dates import TimeMention
from .dosage import (
    _COMPACT_DOSE,
    _DOSE_LINK,
    _DOSE_RE,
    _DURATION,
    _HALF_OF_PRESCRIPTION,
    _ORAL_FORM,
    _REGIMEN_STEP,
    _STRENGTH,
    _dose,
    _preceding_dose,
    _schedule,
)
from .intake_period import action_period
from .language import _END_INTAKE, _PAST_INTAKE, has_predicate
from .language import language as _language
from .prescription_duration import prescription_duration
from .term_matching import Match, _distance, _matches

_SHORT_FREQUENCY = re.compile(r"(?<![\w.,/])\d{1,2}\s*р\.?(?=\s*(?:$|[,;]))")
_REGIMEN_PERIOD = re.compile(
    rf"(?:(?:в|на)\s+)?(?P<ordinal>[а-я]+)\s+(?:{_DURATION.pattern}|(?:день|недел[яю]|сутки)\b)"
)
_REASON = re.compile(r"\b(?:из[- ]за|по\s+причине|в\s+связи\s+с|так\s+как|потому\s+что)\s+(.+)")
_CONTINUE_PLAN = re.compile(r"\bпродолж(?:ить|ать)\b(?:\s+(?:прием|принимать)\b)?")
_SELF_ACTION = re.compile(r"\b(?:самостоятельно|сам[аи]?)\b|^\s*(?:пациент(?:ка)?|больн(?:ой|ая))\b")
_OFFER = re.compile(
    r"\b(?:(?:(?:мы|вы)\s+могли\s+бы|мы\s+можем|вы\s+можете)\s+попробовать"
    r"|давайте\s+попробуем)\b"
)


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
_NEXT_ITEM = re.compile(r"(?<!\S)\d{1,2}\)\s*(?=[а-яa-z■])")
_BEFORE_DOSE = re.compile(r"(?<![\w/-])(?P<word>[а-яa-z][а-яa-z-]{2,}|■+)\s+(?:по\s+)?(?=\[?\d)")
_LIST_SEPARATOR = re.compile(r"[,;](?!\d)")
_MASKED_TIME = re.compile(r"(?:с|до|после|начиная\s+с)\s+■+\s+по\s+\d")


def _unlisted_entry(clause: str, start: int, end: int) -> int:
    """Между двумя режимами может не быть ни запятой, ни обозначения формы."""
    for token in _BEFORE_DOSE.finditer(clause, start, end):
        word = token["word"]
        number = token.end() + int(clause[token.end()] == "[")
        if not _DOSE_RE.match(clause, number, end) or _FREQUENCY.fullmatch(word) or _DOSE_LINK.fullmatch(token[0]):
            continue
        prefix = clause[start:token.start()]
        if not (_DOSE_RE.search(prefix) or _FREQUENCY.search(prefix)):
            continue
        # Отличаем новое имя от связи между частями одной схемы.
        if word.startswith("■"):
            if re.search(r"\bс\s*$", prefix) or token[0].rstrip().endswith(" по"):
                continue
        elif analyzer().word_is_known(word):
            # Языковой словарь знает и названия, отсутствующие в справочнике.
            # Единица, часть режима или уточнение дозы не открывают новую позицию.
            parsed = analyzer().parse(word)[0]
            if (
                parsed.tag.POS != "NOUN" or parsed.tag.case != "nomn"
                or parsed.normal_form in {"неделя", "доза", "дозировка"}
                or _DOSE_RE.fullmatch("1 " + word)
                or _DURATION.fullmatch("1 " + word)
            ):
                continue
        return token.start()
    return end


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
    for offer in _OFFER.finditer(clause):
        hits = meds if meds is not None else _matches(clause)
        if any(
            hit.term.fact_type == "medication"
            and offer.end() <= hit.start
            and _FORM_PREFIX.fullmatch(clause[offer.end():hit.start])
            for hit in hits
        ):
            found.append(Action("prescribed", "prescription", offer.start(), offer.end()))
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


def entry_bounds(
    clause: str, hit: Match, meds: list[Match], actions: list[Action] | None = None,
) -> tuple[int, int, int]:
    """Границы одной позиции с учётом соседних препаратов, включая неизвестные словарю."""
    index = meds.index(hit)
    previous_end = meds[index - 1].end if index else 0
    following_start = meds[index + 1].start if index + 1 < len(meds) else len(clause)
    next_dose = None
    if index + 1 < len(meds):
        next_dose = _preceding_dose(clause, hit.end, following_start, first=False)
        if next_dose is not None:
            following_start = next_dose
    # В списке может быть препарат, которого ещё нет в словаре. Не забираем
    # дозу и глагол из соседней позиции только потому, что имя не распознано.
    original_end = following_start
    if marker := _NEXT_ITEM.search(clause, hit.end, following_start):
        following_start = marker.start()
    for mark in re.finditer(r";|(?<!\d),|,(?!\d)|\b(?:и|либо|или)\b", clause[hit.end:following_start]):
        prefix = clause[hit.start:hit.end + mark.start()]
        if prefix.count("(") > prefix.count(")"):
            continue
        tail = clause[hit.end + mark.end():following_start].lstrip()
        if mark[0] == ";":
            following_start = hit.end + mark.start()
            break
        if (
            original_end < len(clause)
            and _FREQUENCY.fullmatch(tail.strip())
            and (mark[0] == "," or next_dose is not None)
        ):
            following_start = hit.end + mark.start()
            break
        if re.match(r"(?:котор\w*|предпочита\w*|вместо)\b", tail):
            following_start = hit.end + mark.start()
            break
        if _MASKED_TIME.match(tail) or re.match(r"■+\s+по\s+\d", tail) and _MASKED_TIME.search(prefix):
            continue
        if (step := _REGIMEN_STEP.match(tail)) and _DOSE_RE.match(tail, step.end()):
            continue
        # Уточнение дозы после запятой остаётся у текущего препарата.
        if re.match(r"(?:(?:в|по)\s+)?(?:\w+\s+)?доз(?:а|е|ой|ировку|ировка|ировке)\s*[:=–—-]?\s*\d", tail):
            continue
        if (
            (period := _REGIMEN_PERIOD.match(tail))
            and analyzer().word_is_known(period["ordinal"])
            and analyzer().parse(period["ordinal"])[0].tag.POS == "ADJF"
            and _DOSE_RE.search(tail, period.end())
        ):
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

    following_start = _unlisted_entry(clause, hit.end, following_start)
    if actions is None:
        actions = _actions(clause, meds)
    for action in actions:
        if not hit.end <= action.start < following_start:
            continue
        # «Первый 5 мг отменить т. второй 10 мг» без запятой. Сказуемое
        # непосредственно перед новым названием открывает следующую позицию.
        between = clause[action.end:following_start]
        if re.match(r"\s*:\s*[а-яa-z■]", between) or (
            following_start < len(clause)
            and _FORM_PREFIX.fullmatch(between)
            and not re.match(r"\s*[,;]", clause[following_start:])
        ):
            following_start = action.start
            break
    return previous_end, following_start, original_end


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
    previous_end, following_start, original_end = entry_bounds(clause, hit, meds, actions)
    before_name = _preceding_dose(clause, previous_end, hit.start, first=index == 0)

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
        and (
            actions[0].end <= meds[0].start
            or actions[0].start >= meds[-1].end
            and actions[0].end <= entry_bounds(clause, meds[-1], meds, actions)[1]
        )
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
    if (
        action is None and (list_action := _regimen_list_action(clause, actions))
        and list_action.end <= hit.start and any(
            clause[mark.end():hit.start].strip(" \t•–—-") == ""
            for mark in _LIST_SEPARATOR.finditer(clause, list_action.end, hit.start)
        )
    ):
        action = list_action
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
    if action and _OFFER.fullmatch(clause, action.start, action.end):
        # Предложение попробовать препарат сохраняем для проверки отдельно от принятого назначения.
        fields.update(uncertain=True, review_reason="meaning", quality_issue="action")
    if period := action_period(clause, action):
        fields["intake_period"] = period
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
        limit = before_name if before_name is not None else hit.start
        left = 0
        if index:
            separator = r",(?!\d)|\bи\b" if before_name is not None else r",(?!\d)"
            for mark in re.finditer(separator, clause[previous_end:limit]):
                left = previous_end + mark.end()
        for marker in _FREQUENCY.finditer(clause, left, limit):
            if index and (not left or clause[left:marker.start()].strip()):
                continue
            right = action.start if action and marker.end() <= action.start < limit else limit
            if _FORM_PREFIX.fullmatch(clause[marker.end():right]):
                frequency = marker
    portion = clause[hit.end:following_start]
    if frequency:
        fields["frequency"] = frequency[0]
    elif dosage and (short := _SHORT_FREQUENCY.search(portion)):
        fields["frequency"] = short[0]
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
    elif not action and re.search(r"\b(?:после\s+приема|(?:после|с)\s+\w+ени\w*\s+доз\w*)\s*$", clause[:hit.start]):
        fields.update(review_reason="meaning", quality_issue="action")
    if name == "stop" and (reason := _REASON.search(clause, action.end if action else hit.end)):
        fields["reason"] = reason[1].strip(" ,;.")
    prefix = clause[:hit.start] if len(meds) == 1 else ""
    prescription_duration(prefix, portion, fields)
    if fields.get("frequency"):
        fields["frequency"] = " ".join(fields["frequency"].split())
    return fields, action


def _list_heading(line: str) -> tuple[str, int] | None:
    """Вернуть назначение перечня и конец явного заголовка в исходной строке."""
    for kind, field in (("actual", "taken_heading"), ("prescription", "prescription_heading")):
        if match := _language()[field].match(line):
            return kind, match.end()
    if title := re.match(r"план\s+[а-я]+(?:\s*\([^)]*\))*", line):
        tail = line[title.end():]
        if delimiter := re.match(r"\s*[:=]", tail):
            return "prescription", title.end() + delimiter.end()
        if re.match(r"\s*(?:[.\d]|$)", tail) or _FORM_PREFIX.match(tail)[0].strip():
            return "prescription", title.end()
    if ":" in line:
        head = line.partition(":")[0]
        actions = _actions(head, [])
        if (
            len(actions) == 1 and actions[0].action in {"taking", "prescribed"}
            and not _DOSE_RE.search(head[:actions[0].start])
            and not re.search(r"\bне\b", head)
            and not _language()["uncertainty"].search(head)
        ):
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


def _regimen_list_action(clause: str, actions: list[Action]) -> Action | None:
    if len(actions) != 1 or actions[0].action not in {"taking", "prescribed"}:
        return None
    action = actions[0]
    if (
        _DOSE_RE.search(clause, 0, action.end)
        or re.search(r"\bне\b|[!?]", clause)
        or _language()["uncertainty"].search(clause)
        or _OFFER.fullmatch(clause, action.start, action.end)
    ):
        return None
    return action
