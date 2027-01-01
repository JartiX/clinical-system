"""Локальные подсказки для сверки границ пунктов КР с текстовым слоем оригинала."""

import re
from array import array
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass

from ..model_gateway import GatewayError
from ..model_privacy import require_safe_text
from .missing_points import _field, _lines
from .paragraphs import context_start
from .point_splitting import (
    _ACTION,
    _COMMENT,
    _GRADE_LETTERS,
    _LEVELS,
    _MARKER,
)

_TITLE = re.compile(r"(?m)^(\d{1,2}(?:\.\d{1,2}){0,4})(?:\. *| +)([А-ЯЁA-Z].*)$")
_DASH = re.compile(r"[-–—−] +")
_BULLET = re.compile(r"(?m)^[•●▪] +")
_PAGE_REFERENCE = re.compile(r"(?:\.{3,}|…+) *\d+")
_NUMBER = re.compile(r"\d+(?:[.,/]\d+)*")
_GAP = "\ufffd"


def _key(text):
    # Ссылки и числа сохраняются. Этот ключ служит только для поиска, не для замены текста.
    return "".join(c for c in text.lower() if c.isalnum())


def _pages(layers):
    lines = [_lines(layer).splitlines() for layer in layers]
    for i, page in enumerate(lines):
        body = page.copy()
        for side in (0, -1):
            # В некоторых оригиналах текстовый слой содержит номера только на чётных листах.
            if (
                page
                and page[side] == str(i + 1)
                and any(
                    0 <= j < len(lines) and lines[j] and lines[j][side] == str(j + 1)
                    for j in (i - 2, i - 1, i + 1, i + 2)
                )
            ):
                body.pop(side)
                break
        yield "\n".join(body) or _GAP


@dataclass
class _Point:
    item: dict
    start: int
    grade: re.Match
    end: int


def _locate(item, text, key, offsets):
    target = _key(item["text"])
    if len(target) < 12:
        return None
    pos = key.find(target)
    if pos < 0 or key.find(target, pos + 1) >= 0:
        return None
    start = text.rfind("\n", 0, offsets[pos]) + 1
    end = offsets[pos + len(target) - 1] + 1
    # Привязка требует целого пункта от начала строки до его собственной пары оценок.
    if _key(text[start : offsets[pos]]) or _GAP in text[start:end]:
        return None
    # Одинаковая последовательность букв и цифр не делает «1,5» равным «15».
    if _NUMBER.findall(text[start:end]) != _NUMBER.findall(item["text"]):
        return None
    grade = _LEVELS.search(text, end, end + 250)
    if not grade or text[end : grade.start()].strip(" \n.,;:)]»"):
        return None
    if grade["uur"].upper().translate(_GRADE_LETTERS) != (item.get("uur") or "").translate(_GRADE_LETTERS):
        return None
    if int(grade["udd"]) != item.get("udd"):
        return None
    comment = _key(item.get("comment") or "")
    end = grade.end()
    if comment:
        index = bisect_right(offsets, end - 1)
        # Импорт PDF хранит пояснение без напечатанной метки «Комментарий:».
        if (index < len(offsets) and not _COMMENT.match(item["comment"])
                and (label := _COMMENT.match(text, offsets[index]))):
            index = bisect_right(offsets, label.end() - 1)
        if not key.startswith(comment, index):
            return None
        last = offsets[index + len(comment) - 1] + 1
        end = text.find("\n", last)
        if end == -1:
            end = len(text)
        if _key(text[last:end]) or _GAP in text[grade.end() : end]:
            return None
        if _NUMBER.findall(text[grade.end() : end]) != _NUMBER.findall(item["comment"]):
            return None
    return _Point(item, start, grade, end)


def _safe(value):
    try:
        require_safe_text(value)
    except GatewayError:
        return False
    return True


def _section(prefix, contents):
    """Проверяем заголовок повторным вхождением в оглавлении, не по одному номеру."""
    heading = next(reversed(list(_TITLE.finditer(prefix))), None)
    if not heading or _PAGE_REFERENCE.search(prefix, heading.start()):
        return None
    number, title = heading.groups()
    for line in prefix[heading.end() :].strip().splitlines()[:4]:
        if not line[0].islower() or title.endswith((".", "!", "?", ":", ";")) or _MARKER.search(line):
            break
        title += " " + line
    if len(title) < 10 or len(title) > 1024 or _key(number + title) not in contents:
        return None
    return number, title


def _edit(rows, item, field, value):
    before = str(item.get(field) or "")
    if before != str(value):
        rows.append(
            {
                "kind": "edit",
                "id": item["id"],
                "field": field,
                "before": before,
                "after": str(value),
                "start": 0,
                "end": len(before),
            }
        )


def _comment_tail(text, point, following, contents):
    """Пустая строка означает отсутствие находки, None — нужна визуальная сверка."""
    comment = point.item.get("comment") or ""
    if not comment:
        return ""
    if any(_key(h[0])[:28] in contents for h in _TITLE.finditer(text, point.grade.end(), point.end)):
        # Нельзя удалять контекст нового раздела, попавшего внутрь комментария.
        return None
    if not following or not (_COMMENT.match(comment) or _COMMENT.match(text[point.grade.end():point.end].lstrip())):
        return ""
    gap = text[point.end : following.start].strip()
    heading = _TITLE.search(gap)
    tail = gap[: heading.start()].strip() if heading else gap
    if not tail or _GAP in gap or _MARKER.search(tail) or not tail.endswith((".", "!", "?")):
        return ""
    if not (
        heading
        or _BULLET.match(text, following.start)
        or _ACTION.search(text, following.start, following.grade.start())
    ):
        return ""
    # Текстовый слой не различает курсив комментария и отдельный абзац.
    # Предлагаем только явное перечисление. Иначе показываем место для сверки.
    if not _BULLET.search(tail):
        return None
    if not comment.endswith(":") or not _BULLET.match(tail) or len(_BULLET.findall(tail)) < 2:
        return ""
    suffix = _field(tail)
    if (
        not suffix
        or _ACTION.search(tail)
        or len(comment) + len(suffix) >= 12000
        or re.search(r"(?m)^[А-ЯЁA-Z][^.,:;!?\n]{3,88}\n(?=[А-ЯЁA-Z])", tail)
        or not _safe(comment + " " + suffix)
    ):
        return None
    return tail


def structure_findings(snapshot: dict, layers: list[str], *, transitions=None) -> tuple[dict[str, list[dict]], dict[str, int]]:
    """Возвращает только предложения эксперту и номера последних страниц. Снимок неизменен."""
    pages = list(_pages(layers))
    starts = []
    length = 0
    for page in pages:
        starts.append(length)
        length += len(page) + 1
    text = "\n".join(pages)
    offsets = array("I", (i for i, c in enumerate(text) if c.isalnum()))
    key = _key(text)
    points = sorted(
        (point for item in snapshot["items"] if (point := _locate(item, text, key, offsets))),
        key=lambda p: p.start,
    )
    counts = Counter(point.start for point in points)
    points = [point for point in points if counts[point.start] == 1]
    contents = _key("\n".join(p for p in pages[:10] if _PAGE_REFERENCE.search(p)))
    results = defaultdict(list)
    continuations = {}
    parent = previous = None
    for index, point in enumerate(points):
        item = point.item
        page = bisect_right(starts, point.start)
        last = bisect_right(starts, point.end - 1)
        rows = []

        _edit(rows, item, "page", page)
        prefix = text[starts[max(0, page - 3)] : point.start].split(_GAP)[-1]
        section = _section(prefix, contents)
        if (
            section
            and section[0] != item.get("section_no")
            and _safe(section[1])
            and _safe(item.get("section"))
        ):
            _edit(rows, item, "section_no", section[0])
            _edit(rows, item, "section", section[1])

        if (
            previous
            and parent
            and _DASH.match(text, point.start)
            and not text[previous.end : point.start].strip()
            and parent.get("section_no") == item.get("section_no")
        ):
            _edit(rows, item, "continues", parent["id"])
        else:
            parent = item if re.search(r":\s*\n[-–—−] +", text[point.start : point.grade.start()]) else None
        previous = point

        following = points[index + 1] if index + 1 < len(points) else None
        tail = _comment_tail(text, point, following, contents)
        if tail is None:
            review = {"kind": "page", "id": item["id"], "reason": "boundary"}
            if transitions and following:
                rest = text[point.end:following.start].strip()
                if heading := _TITLE.search(rest):
                    rest = rest[:heading.start()].strip()
                position = context_start((item.get("comment") or "") + " " + rest, last, transitions)
                if position and position[0] == len(item["comment"]) and not _MARKER.search(rest):
                    review["outside"] = True
            rows.append(review)
        elif tail:
            suffix = _field(tail).replace(" • ", "\n• ")
            _edit(rows, item, "comment", item["comment"] + "\n" + suffix)
            last = bisect_right(starts, text.index(tail, point.end) + len(tail) - 1)

        if last > page:
            continuations[item["id"]] = last
        if rows:
            for row in rows:
                if last > item["page"]:
                    row["end_page"] = last
            results[str(item["page"])].extend(rows)
    return dict(results), continuations
