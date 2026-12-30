"""Границы следующих разделов в комментариях без изменения текста редакции."""

import re
from collections import OrderedDict, defaultdict
from collections.abc import Iterable
from threading import Lock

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


def section_boundaries(
    items: Iterable[dict], pages: Iterable[str] = ()
) -> dict[str, dict]:
    """Найти начало раздела по номеру и полному заголовку из той же редакции."""
    rows = list(items)
    headings = defaultdict(dict)
    for row in rows:
        number = row["section_no"].strip().rstrip(".")
        for title in (row["section"], row.get("source_section")):
            if title and title.strip():
                headings[number][title.strip()] = None
    for number, title, page in _contents(pages):
        headings[number][title] = page
    result = {}
    for row in rows:
        current = row["section_no"].strip().rstrip(".")
        comment = row.get("comment") or ""
        if not re.fullmatch(_NUMBER, current):
            continue
        for candidate in _BOUNDARY.finditer(comment):
            number = candidate["number"]
            if number not in headings or _number_key(number) <= _number_key(current):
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
    return result


# Редакции неизменяемы, но PDF может быть прикреплён позже. В памяти
# остаются только координаты и заголовки, без файлов и полных комментариев.
_cache: OrderedDict[tuple[str, int | None], dict] = OrderedDict()
_lock = Lock()


def edition_boundaries(edition, pdf_size: int | None) -> dict:
    key = (edition.id, pdf_size)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
        pages = []
        if pdf_size:
            try:
                pages = read_layers(edition.original_pdf, 1, 8)
            except Exception:  # noqa: BLE001 — нечитаемый слой не должен мешать чтению КР
                pages = []
        result = section_boundaries(edition.items, pages)
        _cache[key] = result
        if len(_cache) > 64:
            _cache.popitem(last=False)
        return result
