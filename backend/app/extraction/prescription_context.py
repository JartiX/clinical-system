"""Границы структурированных назначений и доказательства, относящиеся к позиции списка."""

import re
from dataclasses import dataclass

from .dosage import _DOSE_RE
from .language import CLINICAL_TYPES, has_predicate, language, reported_author, speaker
from .medication_actions import _actions, _list_heading
from .prescription_duration import explicit_days, heading_duration
from .term_matching import _fold

_SECTION = re.compile(r"^[^.:;!?\n]{1,60}[:=]")
_LABEL = re.compile(r"[а-яa-z-]+(?:\s+[а-яa-z-]+){0,3}\s*\([^()\n]{1,48}\)\s*[:=]")
_LIST = re.compile(r"^(?:[-–—•*]|\d{1,2}[).]|(?:tab[l]?|caps?|табл?|капс?)\.)\s*", re.IGNORECASE)
_EXAM_SECTION = re.compile(r"^(?:план\s+)?обследовани[ея]\s*[:=]\s*$")


@dataclass(frozen=True)
class Header:
    start: int
    end: int
    explicit: bool
    duration: str | None = None

    def span(self):
        return {"start": self.start, "end": self.end}


def _entry(line: str) -> bool:
    return bool(_LIST.match(line) or _DOSE_RE.search(line) or _LABEL.match(line))


def _header(line: str, offset: int) -> Header | None:
    if heading := _list_heading(line):
        if heading[0] == "prescription":
            return Header(offset, offset + len(line[:heading[1]].rstrip()), True)
        return None
    if title := language()["treatment_heading"].match(line):
        return Header(offset, offset + len(title[0].rstrip()), False)
    return None


def _spans(item, headers):
    spans = item.get("evidence") or [{"start": item["start"], "end": item["end"]}]
    for header in headers:
        if header and header.end <= item["start"] and not any(
            span["start"] <= header.start and header.end <= span["end"] for span in spans
        ):
            spans = [header.span(), *spans]
    return sorted(spans, key=lambda span: span["start"])


def _apply(item, line: str, section: Header, nested: Header | None):
    # Самостоятельный глагол, другой автор или история сильнее заголовка.
    if (
        item.get("author") != "clinician" or item.get("subject", "patient") != "patient"
        or item.get("negated") or item.get("uncertain") or item.get("review_reason") == "subject"
        or item.get("action") not in {"mention", "prescribed"} or _actions(line)
        or not _entry(line)
    ):
        return
    if item["action"] == "mention":
        if section.explicit:
            item.update(action="prescribed", intent="prescription")
        else:
            # «Лечение» бывает анамнезом. Разрешаем модели уточнить тип по контексту.
            item.setdefault("quality_issue", "action")
        item.setdefault("review_reason", "meaning")
    if nested and nested.duration and item.get("quality_issue") != "dose":
        value = nested.duration
        if not item.get("duration_text"):
            item["duration_text"] = value
            if days := explicit_days(value):
                item["duration_days"] = days
        elif item["duration_text"] != value:
            item.update(quality_issue="dose", review_reason="meaning")
    spans = _spans(item, (section, nested))
    if len(spans) > 1:
        item["evidence"] = spans


def prescription_basis(doc, proof, fields):
    """Доказательство назначения для лекарства, которому нет готовой карточки словаря."""
    if fields.action != "prescribed" or fields.author != "clinician" or fields.negated:
        return None
    probe = {
        "fact_type": "medication", "action": "mention", "author": fields.author, "intent": "mention",
        "start": proof.start, "end": proof.end, "uncertain": fields.uncertain,
    }
    link_prescriptions(doc.text, doc.doc_type, [probe])
    if probe["action"] != "prescribed":
        return None
    sources = probe.get("evidence") or [probe]
    if any(not proof.source.visible(src["start"], src["end"]) for src in sources):
        return None
    return probe


def link_prescriptions(text: str, doc_type: str, items: list[dict]):
    """Сохраняем явную рубрику назначения отдельно от дозы, в том числе через подзаголовки."""
    if doc_type not in CLINICAL_TYPES:
        return
    meds = iter(sorted((x for x in items if x["fact_type"] == "medication"), key=lambda x: x["start"]))
    item = next(meds, None)
    if not item:
        return
    offset = 0
    section = nested = None
    blank = False
    for raw in text.splitlines(keepends=True):
        if item is None:
            break
        start = offset + len(raw) - len(raw.lstrip())
        offset += len(raw)
        line = _fold(raw.strip())
        if not line:
            blank = True
            nested = None
            continue
        while item and item["start"] < start:
            item = next(meds, None)
        current = []
        while item and item["start"] < offset:
            current.append(item)
            item = next(meds, None)
        rules = language()
        if (
            speaker(line)[0] or reported_author(line) or rules["history"].search(line)
            or rules["taken_heading"].match(line) or line.endswith("?")
        ):
            section = nested = None
        elif title := _header(line, start):
            following = line[title.end - start:].strip()
            if title.explicit or not section or not section.explicit:
                section = title
            if following and not _entry(following) and not current:
                section = None
            nested = None
        elif section:
            if _EXAM_SECTION.fullmatch(line):
                nested = None
            elif duration := heading_duration(line):
                nested = Header(start, start + len(line), False, duration)
            elif (group := _LABEL.match(line)) and heading_duration(group[0]):
                nested = None
            elif (
                _SECTION.match(line) and not group
                or has_predicate(line) and not _entry(line)
                or blank and not (_LIST.match(line) or _DOSE_RE.search(line))
            ):
                section = nested = None
        blank = False
        if not section:
            continue
        if has_predicate(line) and not _actions(line) and not _entry(line):
            section = nested = None
            continue
        for record in current:
            _apply(record, line, section, nested)
