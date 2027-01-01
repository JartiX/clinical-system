"""Границы следующих разделов в комментариях без изменения текста редакции."""

import re
from collections import OrderedDict, defaultdict
from collections.abc import Iterable
from hashlib import sha256
from threading import Lock

from .paragraphs import context_start, transitions
from .point_splitting import _ACTION, _MARKER, embedded_points
from .printed_pages import read_layers

_NUMBER = r"\d{1,2}(?:\.\d{1,2}){0,4}"
_START = re.compile(rf"^(?P<number>{_NUMBER})(?:\.\s*|\s+)(?P<title>[А-ЯЁA-Z].*)$")
_PAGE = re.compile(r"\.{3,}\s*(\d{1,4})$")
_BOUNDARY = re.compile(
    rf"(?:^|(?<=[.!?]))\s+(?P<number>{_NUMBER})(?:\.\s*|\s+)(?=[А-ЯЁA-Z])"
)


def _contents(pages: Iterable[str]):
    """Собрать полные заголовки оглавления, включая переносы в длинных названиях."""
    for page in pages:
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        if not (
            re.search(r"оглавление|содержание", page, re.IGNORECASE)
            or sum(bool(_PAGE.search(s)) for s in lines) >= 2
        ):
            continue
        parts = []
        number = None
        for line in lines:
            if start := _START.match(line):
                number, parts = start["number"], [start["title"]]
            elif number:
                parts.append(line)
            if number and (end := _PAGE.search(parts[-1])):
                parts[-1] = parts[-1][: end.start()]
                title = " ".join(parts).strip()
                if title and int(end[1]) > 0:
                    yield number, title, int(end[1])
                number = None


def _number_key(number: str):
    return tuple(map(int, number.split(".")))


def is_reference(text: str) -> bool:
    """Отдельная отсылка после оценки без своего маркера комментария или действия."""
    return bool(
        re.fullmatch(
            rf"[^.!?\n]{{0,150}}\bсм\.\s*(?:раздел|главу|таблицу|приложение)\s+{_NUMBER}"
            r"(?:\s*«[^»]+»)?\.?", text, re.IGNORECASE,
        )
        and not _ACTION.search(text) and not _MARKER.search(text)
    )


def section_boundaries(
    items: Iterable[dict], pages: Iterable[str] = (), *, starts=None
) -> dict[str, dict]:
    """Найти начало раздела по номеру и полному заголовку из той же редакции."""
    rows = list(items)
    headings = defaultdict(dict)
    for row in rows:
        number = (row.get("section_no") or "").strip().rstrip(".")
        for title in (row.get("section"), row.get("source_section")):
            if title and title.strip():
                headings[number][title.strip()] = None
    for number, title, page in _contents(pages):
        headings[number][title] = page
    result = {}
    for row in rows:
        current = (row.get("section_no") or "").strip().rstrip(".")
        comment = row.get("comment") or ""
        for candidate in _BOUNDARY.finditer(comment):
            number = candidate["number"]
            if number not in headings or (current and (
                not re.fullmatch(_NUMBER, current) or _number_key(number) <= _number_key(current)
            )):
                continue
            tail = comment[candidate.end() :]
            for title in sorted(headings[number], key=len, reverse=True):
                pattern = r"\s+".join(map(re.escape, title.split()))
                match = re.match(pattern + r"(?=\s|[.:;]|$)", tail, re.IGNORECASE)
                if match and tail[match.end() :].strip(" \r\n\t.:;"):
                    result[row.get("item_id") or row["id"]] = {
                        "start": candidate.start(),
                        "section_no": number,
                        "title": title,
                        "page": headings[number][title],
                    }
                    break
            else:
                continue
            break
        key = row.get("item_id") or row["id"]
        if key in result or not comment or not row.get("page"):
            continue
        position = context_start(comment, row["page"], starts)
        if position is None and is_reference(comment.strip()):
            position = (0, row["page"])
        if position and not _MARKER.search(comment, position[0]):
            offset, page = position
            result[key] = {
                "start": offset, "section_no": current, "title": row.get("section") or "",
                "page": page, "kind": "context", "anchor": comment[offset:].lstrip()[:64],
            }
    return result


def passage_boundaries(items: Iterable[dict], pdf: bytes | None) -> dict:
    """Сверять заголовки и положение контекста с фактическим текстом черновика."""
    layers = []
    if pdf:
        try:
            layers = read_layers(pdf, 1, 10)
        except Exception:  # noqa: BLE001 — нечитаемый слой не должен мешать чтению КР
            layers = []
    return section_boundaries(items, layers, starts=transitions(pdf))


def point_comment(item, boundaries):
    """Для сопоставления исключить чужие рекомендации и контекст соседнего раздела."""
    comment = item.get("comment") or ""
    boundary = boundaries.get(item.get("item_id") or item["id"])
    if boundary:
        start = boundary["start"]
        anchor = boundary.get("anchor") or boundary["section_no"]
        if 0 <= start < len(comment) and comment[start:].lstrip().startswith(anchor):
            comment = comment[:start]
    if parts := embedded_points(comment):
        comment = comment[:parts[0]["start"]]
    return comment.rstrip()


# Редакции неизменяемы, но PDF может быть прикреплён позже. Разные
# оригиналы одинакового размера не должны делить метаданные.
_cache: OrderedDict[tuple[str, bytes | None], dict] = OrderedDict()
_lock = Lock()


def edition_boundaries(edition, pdf_size: int | None) -> dict:
    original = edition.original_pdf if pdf_size else None
    key = (edition.id, sha256(original).digest() if original else None)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
        result = passage_boundaries(edition.items, original)
        _cache[key] = result
        if len(_cache) > 64:
            _cache.popitem(last=False)
        return result
