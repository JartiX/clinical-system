"""Границы исследований, владельцы бланков и общий контекст нескольких показателей."""

import re
from dataclasses import dataclass

from ..morphology import analyzer
from .dates import find_time_mentions
from .language import (
    boundaries,
    person_cases,
    reported_author,
    speaker,
    subject_of,
    third_party_reference,
)
from .measurement_values import missing_measurement
from .measurements import (
    NON_BLOOD_MATERIAL,
    invalid_observation,
    mark_specimen,
    mask_decimal_intervals,
    specimen_name,
)

_STUDY = re.compile(
    r"\b(?P<ecg>экг|электрокардиограмм\w*)\b|\b(?:анализ\w*|биохимия|бланк\w*|лаборатор\w*)\b"
)
_RESET = re.compile(r"(?:^|[.!?;,]\s+)(?:у\s+(?:пациент\w*|меня)|(?:сам\s+)?пациент\w*|врач|осмотр|жалобы)\b")
_SPACES = re.compile(r"\s*")
_UNRESOLVED = re.compile(r"\b(?:его|ее|их|него|нее|них|чей|чья)\b|\[[^]]+\]")
_SPECIMEN = re.compile(
    r"\b(?:(?:анализ|исследовани|микроскопи|посев|образец|проб)\w*\s+"
    rf"(?P<material>{NON_BLOOD_MATERIAL})|оам)\b|^(?P<heading>{NON_BLOOD_MATERIAL})\s*(?=:)"
)
_CLOSE_LAB = re.compile(
    r"^(?:жалоб\w*|анамнез\w*|(?:соматическ\w*|психическ\w*|объективн\w*)\s+статус|"
    r"осмотр\w*|диагноз\w*|назначени\w*|рекомендаци\w*|лечение|состояние)\b"
)
_PLANNED_STUDY = re.compile(r"\b(?:рекомендова\w*|назначен\w*|план\b|предстоит)\b")
_RESULT_SECTION = re.compile(
    r"(?:(?:выполненн\w*|проведенн\w*)\s+(?:исследовани\w*|обследовани\w*)|"
    r"результат\w*\s+(?:исследовани\w*|обследовани\w*|осмотр\w*))\s*[:.]?"
)


def result_section(text: str) -> bool:
    """Рубрика результатов завершает предшествующую область назначений или биоматериала."""
    return bool(_RESULT_SECTION.fullmatch(text))


@dataclass(frozen=True)
class StudyScope:
    skip: int = 0
    review: tuple[int, int] | None = None


def _unclear_heading(lead: str, heading: re.Match) -> bool:
    # Неизвестная подпись после названия исследования не доказывает принадлежность.
    title = lead.split(":", 1)[0]
    if _UNRESOLVED.search(title):
        return True
    suffix = title[heading.end() :].strip()
    return bool(re.fullmatch(r"[а-я]{3,48}", suffix) and not analyzer().word_is_known(suffix))


def separate_study(previous: str, current: str) -> bool:
    """Новый бланк после нумерованного заключения не наследует его объекты исследования."""
    title, separator, _ = current.partition(":")
    heading = _STUDY.match(title)
    if not separator or not heading or _unclear_heading(title, heading):
        return False
    if not re.search(r"№\s*[\d■]+", previous) or subject_of(title, "clinician", study=True) != "patient":
        return False
    # Одушевлённая форма множественного числа в результате исследования
    # сама по себе не называет владельца. Явную принадлежность не снимаем.
    found = False
    for word in re.findall(r"\b[а-я]{3,48}\b", previous):
        form = analyzer().parse(word)[0].tag
        if form.POS == "VERB":
            return False
        if person_cases(word):
            if form.number != "plur" or form.case != "nomn":
                return False
            found = True
    return found


def independent_reading(previous: str, current: str) -> bool:
    """Завершённый перечень жалоб не указывает владельца новой строки осмотра."""
    if not (
        re.match(r"жалобы\b", previous)
        and re.search(r"\bжалоб\s+нет\s*$", previous)
        and not re.search(r"■|\[|\b(?:у|он[аи]?|его|ее|их|ему|ей|им)\b", previous + " " + current)
    ):
        return False
    if (
        reported_author(previous) == "informant" or subject_of(previous, "clinician") == "other"
        or third_party_reference(current) or subject_of(current, "clinician") != "patient"
    ):
        return False
    # Единственное упоминание во множественном числе при сказуемом
    # в перечне не задаёт владельца отдельного численного результата.
    words = re.findall(r"\b[а-я]+\b", previous)
    actors = [i for i, word in enumerate(words) if person_cases(word)]
    if len(actors) != 1 or not actors[0]:
        return False
    index = actors[0]
    actor = analyzer().parse(words[index])[0].tag
    predicate = analyzer().parse(words[index - 1])[0].tag
    return (
        actor.case == "nomn" and actor.number == "plur" and predicate.POS == "VERB"
        and predicate.number == "plur" and predicate.transitivity == "tran"
    )


def study_lines(text: str) -> list[str]:
    """Отделить начало исследования в середине строки без изменения ни одного смещения."""
    lines = []
    for line in text.splitlines(keepends=True):
        cursor = 0
        if _STUDY.search(line):
            for mark in boundaries(line):
                if mark[0].startswith(","):
                    continue
                start = mark.end()
                if _STUDY.match(line, _SPACES.match(line, start).end()):
                    lines.append(line[cursor:start])
                    cursor = start
        lines.append(line[cursor:])
    return lines


def study_scopes(lines: list[str]) -> dict[int, StudyScope]:
    """Один контекст для строк бланка, таблиц и дословных цитат модели."""
    scopes = {}
    blocked = False
    review = None
    heading_span = None
    offset = 0
    for index, raw in enumerate(lines):
        line = raw.strip()
        indent = len(raw) - len(raw.lstrip())
        start = offset + indent
        offset += len(raw)
        if not line:
            # После разрыва блока не выбрасываем возможные собственные результаты.
            # Без явной смены владельца они требуют ручной проверки.
            if blocked:
                blocked, review = False, heading_span
            continue
        lead = re.split(r"[.!?;]\s+", line, maxsplit=1)[0]
        heading = _STUDY.search(lead)
        if heading or line.endswith(":"):
            role, _ = speaker(lead)
            # Заголовок раздела с адресатом или исполнителем не называет
            # владельца лабораторного бланка. Владельца уточняем по самому заголовку.
            title = lead.split(":", 1)[0] if not heading else lead
            owner = subject_of(title, reported_author(title, role or "clinician"), study=bool(heading))
            if (
                owner == "patient" and heading and lead == line and line.endswith((".", "!", ";"))
                and invalid_observation(lead)
                and any(
                    analyzer().parse(w)[0].tag.POS == "INFN"
                    for w in re.findall(r"\b[а-я]+\b", lead[:heading.start()])
                )
            ):
                # Законченная инструкция об обследовании не открывает бланк.
                # Проверка чисел внутри самой строки остаётся у разбора измерений.
                if not blocked and not review:
                    continue
            elif owner == "other" or (invalid_observation(lead) and (line.endswith(":") or lead == line)):
                blocked, review = True, None
                heading_span = (start, start + len(lead))
            elif heading and (owner == "unclear" or _unclear_heading(lead, heading)):
                heading_span = (start, start + len(lead))
                blocked, review = False, heading_span
            elif _RESET.match(line) or re.search(r"\b(?:пациент\w*|моя|мои|мое)\b", lead):
                blocked, review = False, None
        elif _RESET.match(line):
            blocked, review = False, None
        if blocked:
            own = _RESET.search(line, 1)
            scopes[index] = StudyScope(skip=len(raw) if not own else indent + own.start() + 1)
            if own:
                blocked = False
        elif review:
            scopes[index] = StudyScope(review=review)
    return scopes


_NEW_READING = re.compile(
    r"\b(?:повторн\w*|утром|вечером|днем|ночью|после\s+\w+|до\s+нагрузки|в\s+покое|"
    r"ранее|раньше|вчера|затем|позже|через\s+\w+|\d{1,2}:\d{2})\b"
)


@dataclass(frozen=True)
class Study:
    """Границы одного заключения и явная дата из его заголовка."""

    kind: str
    start: int
    end: int
    date: str | None
    author: str
    specimen: str | None = None


def keep_specimen(fact: dict, study: Study) -> None:
    """Код бланка крови не переносится на другой биоматериал без отдельного словарного понятия."""
    mark_specimen(fact, fact["label"], study.specimen)
    fact.setdefault("measurement_position", fact["start"])
    if study.start < fact["start"]:
        fact["evidence"] = [
            {"start": study.start, "end": study.end},
            *(fact.get("evidence") or [{"start": fact["start"], "end": fact["end"]}]),
        ]


def study_context(
    current: Study | None, clause: str, start: int, author: str, facts: list[dict], kinds: dict
) -> Study | None:
    heading = _STUDY.search(clause)
    sample = _SPECIMEN.search(clause)
    if result_section(clause):
        return None
    if sample and (invalid_observation(clause) or missing_measurement(clause) or _PLANNED_STUDY.search(clause)):
        return None
    inputs = [kinds.get(f.get("code")) for f in facts if kinds.get(f.get("code")) in {"heart_rate", "qt"}]
    if _NEW_READING.search(clause) or len(inputs) > len(set(inputs)):
        # Разные условия измерения нельзя объединять, даже если дата и документ совпадают.
        for fact in facts:
            if kinds.get(fact.get("code")) in {"heart_rate", "qt"}:
                fact["ambiguous_pair"] = True
        current = None
    if heading or sample:
        dates = [
            d
            for d in find_time_mentions(mask_decimal_intervals(clause), None)
            if d.precision == "day" and d.value
        ]
        day = dates[0].value.isoformat() if len(dates) == 1 else None
        specimen = specimen_name(sample["material"] or sample["heading"] or "моча") if sample else None
        current = Study(
            "ecg" if heading and heading["ecg"] else "lab",
            start, start + len(clause), day, author, specimen,
        )
    if not current or current.author != author:
        return None
    allowed = {"ecg", "qt", "qtc", "heart_rate"} if current.kind == "ecg" else {"lab"}
    related = [f for f in facts if kinds.get(f.get("code")) in allowed]
    if (
        not heading and not sample
        and not related
        and not re.match(r"^(?:показатель|референс|результат|ед\.?\s*изм)", clause)
    ):
        # Не каждый компонент бланка присутствует в словаре. Раздел остаётся
        # действующим до начала самостоятельного клинического раздела.
        return current if current.specimen and not _CLOSE_LAB.match(clause) else None
    for fact in related:
        if current.kind == "ecg":
            fact["ecg_block"] = current.start
        if current.specimen:
            keep_specimen(fact, current)
        if (
            current.start < start
            and fact.get("date_origin") != "text"
            and (current.date or current.kind == "ecg")
        ):
            if current.date:
                fact.update(date=current.date, date_origin="text", precision="day")
            if not current.specimen:
                fact["evidence"] = [
                    {"start": current.start, "end": current.end},
                    *(fact.get("evidence") or [{"start": fact["start"], "end": fact["end"]}]),
                ]
    return current
