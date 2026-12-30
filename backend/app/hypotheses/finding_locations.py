"""Подсветка только совпавших с текстовым слоем строк исходной сверки."""

from collections import OrderedDict
from contextlib import closing
from hashlib import sha256

import pypdfium2 as pdfium

from ..assistant.plans import digest
from .grade_images import compact, page_lines
from .printed_pages import _lock

# В памяти остаются только отпечатки и координаты, без PDF и текста замечаний.
_regions: OrderedDict[str, dict] = OrderedDict()


def _match(rows, targets, *, heading=False):
    content = "".join(line for _, line, _, _ in rows)
    hits = set()
    for target in targets:
        start = content.find(target)
        if start < 0:
            continue
        if content.rfind(target) != start:
            return None
        hits.add((start, start + len(target)))
    if len(hits) != 1:
        return None
    start, end = hits.pop()
    offset = 0
    bounds = []
    for page, line, top, bottom in rows:
        after = offset + len(line)
        if offset < end and start < after:
            if heading and (offset < start or after > end):
                return None
            if not 0 <= top < bottom <= 1:
                return None
            if not bounds or page == bounds[0][0]:
                bounds.append((page, top, bottom))
        offset = after
    if not bounds:
        return None
    top = max(0, min(b[1] for b in bounds) - 0.006)
    bottom = min(1, max(b[2] for b in bounds) + 0.006)
    if top == 0 and bottom == 1:
        return None
    return {"page": bounds[0][0], "top": top, "bottom": bottom}


def _scan(pdf, pages, numbers, section_page, headings, point):
    with pdfium.PdfDocument(pdf) as doc:
        if len(doc) != pages:
            return {}
        layers = {}
        for number in sorted(set(numbers) | ({section_page} if headings else set())):
            with closing(doc[number - 1]) as sheet:
                layers[number] = [
                    (number, compact(line), top, bottom) for line, top, bottom in page_lines(sheet, number)
                ]
    result = {}
    if headings and (region := _match(layers[section_page], headings, heading=True)):
        result["section"] = region
    if numbers and all(layers[num] for num in numbers):
        rows = [line for num in numbers for line in layers[num]]
        if region := _match(rows, [point]):
            result["point"] = region
    return result


def finding_locations(check, row):
    """Поиск в пределах страниц конкретного замечания. Совпадения по сходству не используем."""
    identifier = row.get("id") or (row.get("observation") or {}).get("point")
    item = row.get("candidate") or next((p for p in check.snapshot["items"] if p["id"] == identifier), {})
    page = row["page"]
    first, last = row.get("source_page", page), row.get("end_page", page)
    if not 1 <= first <= page <= last <= check.pages:
        return {}
    section_page = item.get("section_page") or row.get("section_page") or page
    title = item.get("source_section") or item.get("section")
    number = item.get("section_no")
    headings = []
    if title and number and 1 <= section_page <= page:
        headings = [compact(number.rstrip(".") + dot + title) for dot in ("", ".")]
    point = compact(item.get("text") or row.get("quote") or "").lstrip("•●▪")
    # Продолжение текста ищем максимум на следующем листе, как при сверке.
    start = item.get("page") or page
    numbers = tuple(range(start, min(start + 1, last) + 1)) if first <= start <= last and len(point) >= 12 else ()
    if not numbers and not headings:
        return {}
    key = digest(check.fingerprint, check.pages, numbers, section_page, headings, point)
    with _lock:
        if key in _regions:
            _regions.move_to_end(key)
            return _regions[key]
    pdf = check.pdf
    if digest(sha256(pdf).hexdigest(), check.snapshot) != check.fingerprint:
        return {}
    with _lock:
        if key in _regions:
            return _regions[key]
        try:
            result = _scan(pdf, check.pages, numbers, section_page, headings, point)
        except Exception:  # noqa: BLE001 — повреждение текстового слоя не мешает чтению изображения
            return {}
        _regions[key] = result
        if len(_regions) > 1024:
            _regions.popitem(last=False)
        return result
