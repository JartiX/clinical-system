"""Отличие состоявшегося события от плана, упоминания и результата."""

import re

from ..morphology import analyzer
from .dates import TimeMention
from .language import has_predicate
from .medication_actions import Action
from .term_matching import Match

_PAST = re.compile(r"\b(?:предыдущ|прошл|минувш|последн)\w*\s+$")
_DURING = re.compile(r"(?:\b(?:во?|за)\s+(?:начале\s+)?(?:время|период\w*|ходе)|^время)\s+$")
_INTERVAL = re.compile(r"\s*[:(]?\s*(?:с\s+)?[\d■][\d.■]*(?:\s*г\.?)?\s*(?:по|[-–—])\s*[\d■][\d.■]*")
_PLAN = re.compile(r"\bплан\s+(?:обследовани\w*|лечения|ведени\w*)\b")
_WORD = re.compile(r"\b[а-я]+\b")
_PROPOSED = {
    "назначить", "рекомендовать", "планировать", "планироваться", "запланировать", "предстоять", "направить",
}
_PERFORMED = {"состояться", "произойти", "завершиться", "завершить", "провести", "пройти", "заняться", "проводиться"}
_CANCELLED = re.compile(r"\s+(?:был[оаи]?\s+)?(?:отмен\w*|перенесен\w*|не\s+(?:требу|планиру|запланир)\w*)\b")
_CONDITION = re.compile(r"\b(?:при|если|в\s+случае)\s+")


def condition_start(before: str, literal: str) -> int | None:
    """Проверить грамматическую связь с условием, не захватывая само назначение."""
    markers = list(_CONDITION.finditer(before))
    if not markers:
        return None
    marker = markers[-1]
    gap = before[marker.end():]
    if ":" in gap or ";" in gap:
        return None
    if marker[0].startswith("если"):
        return marker.start() if "," not in gap else None
    first = _WORD.search(literal)
    if not first:
        return None
    # Условие назначения и уточнение ранее названного события имеют разные связи.
    cases = {p.tag.case for p in analyzer().parse(first[0])}
    expected = "loct" if marker[0].startswith("при") else "gent"
    forms = [analyzer().parse(word)[0].tag for word in _WORD.findall(gap)]
    if any(f.POS in {"VERB", "PRTS", "INFN", "PREP"} for f in forms):
        return None
    if expected in cases or ("gent" in cases and any(f.POS == "NOUN" and f.case == expected for f in forms)):
        return marker.start()
    return None


def conditional_instruction(text: str) -> bool:
    """Первая глагольная группа отличает инструкцию от рассказа о прошлом."""
    for word in _WORD.finditer(text):
        form = analyzer().parse(word[0])[0]
        if form.tag.POS in {"VERB", "PRTS", "INFN"}:
            return (
                form.tag.POS == "INFN" or form.tag.mood == "impr" or form.normal_form in _PROPOSED
                or form.tag.tense == "futr" and form.tag.person == "1per" and form.tag.number == "plur"
            )
    return False


def past_condition(text: str) -> bool:
    """При явном указании на прошлое не советуем отвергать описание как чисто условное."""
    forms = (analyzer().parse(word)[0].tag for word in _WORD.findall(text))
    return historical_event(text) or any(f.tense == "past" and f.POS in {"VERB", "PRTF", "PRTS"} for f in forms)


def historical_event(before: str) -> bool:
    """Явно прошедший эпизод, дата которого не равна дате документа."""
    return bool(_PAST.search(before) or re.search(r"\bв\s+анамнезе\s*[:–—-]?\s*$", before))


def masked_event_date(before: str, after: str) -> bool:
    """Скрытый срок нельзя восстанавливать по дате документа."""
    return bool(
        re.match(r"\s*[:(]?\s*(?:(?:с|от|на)\s+)?■", after)
        or re.search(r"\bдата\s+(?:\w+\s+)?$", before) and "■" in after
    )


def _recorded_visit(code: str, before: str, after: str, doc_type: str | None) -> bool:
    """Ретроспективный интервал или письменное заключение подтверждают эпизод."""
    if code == "hospitalization" and _INTERVAL.match(after):
        return doc_type == "discharge_summary" or bool(
            re.search(r"\b(?:находил\w*|с\s+(?:клиническим\s+)?диагнозом)\b", after)
        )
    return code == "consultation" and bool(
        re.match(r"[^:]{0,80}\bзаключени[ея]\s*:\s*[а-я]", after)
        or re.search(r"\bдал[аи]?\s+(?:\w+\s+)?$", before)
    )


def _during_past_event(before: str, after: str) -> bool:
    if not (period := _DURING.search(before)):
        return False
    phrase = before[:period.start()].rsplit(",", 1)[-1] + " " + after.split(",", 1)[0]
    return not re.search(r"\bбуд(?:ет|ут)\b", phrase) and any(
        analyzer().parse(word)[0].tag.tense == "past" for word in _WORD.findall(phrase)
    )


def _continued_heading(before: str, literal: str, after: str) -> bool:
    """У продолжения рубрики «сведения о … и …:» предлог мог остаться в предыдущей строке."""
    first = re.fullmatch(r"\s*([а-я]+)\s+и\s+", before)
    if not first or not after.lstrip().startswith(":"):
        return False
    return analyzer().parse(first[1])[0].tag.case == "loct" and any(
        form.tag.case == "loct" for form in analyzer().parse(literal)
    )


def prospective_action(before: str, literal: str) -> bool:
    """Прошедшее время желания или плана не доказывает выполнения зависимого действия."""
    clause = (before.rsplit(",", 1)[-1] + literal).rsplit(";", 1)[-1]
    forms = [analyzer().parse(word)[0] for word in _WORD.findall(clause)]
    for index, verb in enumerate(forms):
        if verb.tag.POS != "INFN":
            continue
        for marker in reversed(forms[:index]):
            if marker.tag.POS in {"VERB", "PRTS", "INFN"}:
                if marker.normal_form in _PROPOSED or marker.normal_form in {
                    "хотеть", "захотеть", "собираться", "решить", "намереваться", "попросить", "пытаться",
                }:
                    return True
                break
    return False


def _event_action(before: str, literal: str, after: str, actions: list[Action]) -> str | None:
    """Проверить сказуемое самого события и ближайшие грамматические связи."""
    left = before.rsplit(",", 1)[-1]
    right = after.split(",", 1)[0].split(":", 1)[0]
    if prospective_action(before, literal):
        return "mention"
    if re.search(r"\b(?:мог\w*|мож\w*|хотел\w*|(?:по)?просил\w*|отказал\w*)\s+(?:бы\s+)?(?:\w+\s+){0,2}$", left):
        return "mention"
    if re.search(r"\b(?:необходимо|нужно|нужн[аы]|следует)\s+(?:\w+\s+){0,2}$", left):
        return "prescription"
    if re.search(r"\bбуд(?:ет|ут)\s+$", left) or re.match(r"\s+(?:был[оаи]?\s+)?(?:нужн|необходим)\w*\b", right):
        return "prescription"
    first = analyzer().parse(literal.split()[0])[0]
    # «Выписался из стационара» не является назначением, хотя начало слова
    # совпадает с глаголом, который используется в записях о препаратах.
    if first.tag.POS in {"VERB", "PRTS"} and first.tag.tense == "past":
        return "actual"
    # Слова из другого поля, перечисления или зависимой части предложения
    # не должны переносить статус препарата на предшествующее событие.
    prior = list(_WORD.finditer(left))[-4:]
    following = list(_WORD.finditer(right))[:4] if first.tag.case not in {"ablt", "gent", "loct"} else []
    if following and analyzer().parse(following[0][0])[0].tag.case == "gent":
        following = following[1:]
    auxiliary = False
    for words, offset in ((reversed(prior), len(before) - len(left)), (following, len(before) + len(literal))):
        for word in words:
            form = analyzer().parse(word[0])[0]
            if form.tag.POS not in {"VERB", "PRTS", "PRTF", "INFN"}:
                if form.tag.POS in {"NOUN", "PREP", "CONJ"} and word[0] != "курс":
                    break
                continue
            if form.normal_form in _PROPOSED or any(
                action.start == offset + word.start() and action.intent == "prescription"
                and action.action == "prescribed" for action in actions
            ):
                return "prescription"
            if form.normal_form in _PERFORMED:
                if form.tag.POS == "INFN":
                    return "mention"
                if form.tag.tense == "futr" or form.tag.mood == "impr":
                    return "prescription"
                return "actual"
            if form.normal_form == "быть" and form.tag.tense == "past":
                auxiliary = True
                continue
            break
    return "actual" if auxiliary else None


def _referral(prefix: str) -> bool:
    """Направление с зависимым инфинитивом не подтверждает посещение."""
    words = re.findall(r"\b[а-я]+\b", prefix)
    if not words or analyzer().parse(words[-1])[0].tag.POS != "INFN":
        return False
    for word in reversed(words[:-1]):
        forms = analyzer().parse(word)
        if any(f.normal_form == "направить" for f in forms):
            return True
        if forms[0].tag.POS in {"VERB", "PRTS"}:
            break
    return False


def _event_fields(
    clause: str, hit: Match, context: str | None, actions: list[Action],
    author: str, times: list[TimeMention], negated: bool, check_denial: bool,
    facts: list[dict], quote_start: int, end: int, *, doc_type: str | None = None,
) -> dict | None:
    """Различить упоминание, направление, результат и совершившееся событие."""
    term = hit.term
    fields = {"negated": negated}
    # Раздел плана, направление и список процедур не подтверждают проведения.
    before, after = clause[:hit.start], clause[hit.end:]
    outcome = re.search(r"\b(?:исход|итог|результат|заключени)\w*\s+$", before)
    if outcome and len(re.findall(r"[-–—]\s*\d+\b", after)) > 1:
        # Бланк с несколькими альтернативами не подтверждает выбор одной из них.
        return None
    literal = clause[hit.start:hit.end]
    if _continued_heading(before, literal, after):
        return None
    illness = term.code in {"exacerbation", "anxiety_worsening"}
    if outcome:
        # В одной строке формы бывает несколько полей с названием
        # события. Цитата у них общая, второго утверждения нет.
        missing = not after.strip(" :–—-■") or re.search(r"\b(?:нет|не|неизвест\w*|отсутству\w*)\b", after)
        fields.update(review_reason="meaning", quality_issue="action", _outcome=True)
        fields["intent"] = "actual" if term.code == "hospitalization" and not missing else "mention"
        if missing:
            # Отсутствие результата не является отрицанием самого события.
            fields["negated"] = False
        for entry in facts:
            if (
                entry["code"] == term.code and entry["start"] == quote_start and entry["end"] == end
                and entry.get("intent") != "prescription" and entry["negated"] == fields["negated"]
            ):
                if fields["intent"] == "actual" and entry.get("intent") == "mention":
                    entry.update(fields)
                return None
    elif check_denial and not negated and re.search(r"\bбез\s+$", before):
        fields.update(intent="mention", review_reason="meaning", quality_issue="denial")
    elif re.search(r"\b(?:до|после|по поводу|срок\w*|причин\w*|показани\w*\s+для)\s+(?:\w+\s+)?$", before):
        fields.update(intent="mention", review_reason="meaning", quality_issue="action")
    elif re.search(r"\bесли\b[^,]*$", before):
        fields.update(intent="mention", uncertain=True, review_reason="meaning", quality_issue="condition")
    elif _CANCELLED.match(after):
        fields["intent"] = "mention"
    elif historical_event(before) or _during_past_event(before, after):
        fields["intent"] = "actual"
        if not times or "■" in clause[hit.end:].split(",", 1)[0]:
            fields.update(review_reason="meaning", quality_issue="action")
    elif re.search(r"\bнастоящ\w+\s+$", before) and has_predicate(after):
        fields["intent"] = "actual"
    elif re.search(r"\bцель\s+$", before):
        fields["intent"] = "actual" if re.match(r"\s*:?\s*достигнут\w*\b", after) else "mention"
    elif (
        re.search(r"\b(?:направлен[аоы]?|направление|направля\w*|записан[аы]?)\s+на\s+(?:\w+\s+)?$", before)
        or re.search(r"\bна\s+(?:\w+\s+)?$", before) and re.match(r"\s+(?:записан|направлен)[аы]?\b", after)
        or _referral(before)
    ):
        fields["intent"] = "prescription"
    elif illness and re.search(r"\bпри\s+(?:\w+\s+)?$", before) and (
        context == "prescription" or any(a.intent == "prescription" for a in actions)
    ):
        fields.update(intent="mention", uncertain=True, review_reason="meaning", quality_issue="condition")
    elif illness and re.search(r"\bпри\s+(?:\w+\s+)?$", before) and has_predicate(after):
        # Условие рекомендации уже отделено до вызова. В рассказе о прошлом
        # нет отдельного утверждения о времени самого события.
        return fields
    elif re.search(r"\b(?:на|про|без)\s+$", before) or re.search(r"\bобеспокоен\w*\s+(?:\w+\s+)?$", before):
        fields["intent"] = "mention"
    elif illness and (has_predicate(literal) or re.match(r"\s+(?:не\s+)?(?:проходил\w*|идет)\b", after)):
        fields["intent"] = "actual"
    elif intent := _event_action(before, literal, after, actions):
        fields["intent"] = "mention" if illness and intent == "prescription" else intent
    elif (context == "prescription" or _PLAN.search(before)) and not illness:
        fields["intent"] = "prescription"
    elif _recorded_visit(term.code, before, after, doc_type):
        fields.update(intent="actual", review_reason="meaning", quality_issue="action")
    elif not negated:
        fields["intent"] = "mention"
    if fields.get("intent") in {"mention", "prescription"} or author != "clinician" and not negated:
        fields.setdefault("review_reason", "meaning")
        fields.setdefault("quality_issue", "action")
    return fields
