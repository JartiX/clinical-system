"""Связь пунктов с листами оригинала для чтения, черновика и повторной сверки."""

import re
from bisect import bisect_right
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import accumulate
from threading import Lock

from .point_splitting import _COMMENT, _GRADE_LETTERS, _LEVELS
from .printed_pages import read_layers
from .section_context import passage_boundaries


@dataclass(frozen=True)
class CommentRange:
    end_page: int
    visible_chars: int


def _compact(value):
    return "".join(value.replace("\x02", "-").split())


def long_comments(items, page, layers):
    """Привязать длинный комментарий полностью, включая страницы за парой снимков."""
    if len(layers) < 3:
        return {}
    sheets = []
    for number, layer in enumerate(layers, page):
        lines = layer.strip().splitlines()
        if not lines:
            break
        if lines[0].strip() == str(number):
            lines.pop(0)
        if lines and lines[-1].strip() == str(number):
            lines.pop()
        sheet = "\n".join(lines)
        if not sheet or "\ufffd" in sheet:
            break
        sheets.append(sheet)
    if len(sheets) < 3:
        return {}
    raw = "\n".join(sheets)
    text = _compact(raw)
    ends = list(accumulate(len(_compact(sheet)) for sheet in sheets))
    offsets = None
    result = {}
    for item in items:
        if item["page"] != page or not item.get("comment"):
            continue
        body = _compact(item["text"])
        comment = _compact(item["comment"])
        start = text.find(body)
        pos = text.find(comment)
        if (
            len(body) < 12
            or not 0 <= start < ends[0]
            or text.rfind(body) != start
            or not start + len(body) < pos < ends[1]
            or text.rfind(comment) != pos
            or pos + len(comment) <= ends[1]
        ):
            continue
        if offsets is None:
            offsets = [m.start() for m in re.finditer(r"\S", raw)]
        between = raw[offsets[start + len(body)] : offsets[pos]].strip()
        grade = _LEVELS.match(between)
        if (
            not grade
            or grade["uur"].upper().translate(_GRADE_LETTERS)
            != (item.get("uur") or "").translate(_GRADE_LETTERS)
            or int(grade["udd"]) != item.get("udd")
        ):
            continue
        label = between[grade.end() :].strip().rstrip(".;")
        if label and not _COMMENT.fullmatch(label):
            continue
        # Индекс в исходной строке, без замены её пробелов и переносов.
        edge = ends[1] - pos
        cut = next(m.start() for i, m in enumerate(re.finditer(r"\S", item["comment"])) if i == edge)
        result[item["id"]] = CommentRange(page + bisect_right(ends, pos + len(comment) - 1), cut)
    return result


def continuations(items, page, layer, following):
    """Подтверждённое окончание пункта или комментария на соседнем листе."""
    if not following:
        return {}
    current = "".join(layer.split())
    after = "".join(following.split())
    found = {}
    for item in items:
        if item["page"] != page:
            continue
        last = _ending(item)
        # Короткий хвост может пересекать границу страниц. Учитываем его,
        # только если продолжение начинается с уникального конца исходной фразы.
        left = current[-len(last) :]
        joint = left + after[: len(last)]
        start = joint.find(last)
        printed = len(left) - start
        if (
            len(last) >= 16
            and last not in current
            and (
                after.count(last) == 1
                or (start >= 0 and last not in after and printed >= 8 and len(last) - printed >= 16)
            )
        ):
            found[item["id"]] = page + 1
    return found


def _ending(item):
    return "".join((item.get("comment") or item["text"]).split())[-64:]


# Обновление одной карточки не должно заново открывать все страницы. В кэше
# только хеши хвостов и номера страниц, без текста и PDF пользователей.
_cache: OrderedDict[bytes, dict] = OrderedDict()
_lock = Lock()


def _spans(pdf, items, pages):
    if not pdf:
        return {}
    pending = defaultdict(dict)
    key = sha256(pdf).digest()
    with _lock:
        known = _cache.setdefault(key, {})
        _cache.move_to_end(key)
        if len(_cache) > 16:
            _cache.popitem(last=False)
        result = {}
        for row in items:
            page = row["page"]
            ending = _ending(row)
            if not 1 <= page < pages or len(ending) < 16:
                continue
            token = page, sha256((row["text"] + "\x00" + (row.get("comment") or "")).encode()).digest()
            if token not in known:
                pending[page][row["id"]] = (row, token)
            elif known[token]:
                result[row["id"]] = known[token]
        # Ограничиваем объём одновременно читаемого слоя у больших оригиналов.
        while pending:
            first = min(pending)
            last = min(pages, first + 24)
            try:
                layers = read_layers(pdf, first, min(pages, last + 2))
            except Exception:  # noqa: BLE001 — ошибка слоя не блокирует редактор
                break
            for page in range(first, last):
                group = pending.pop(page, {})
                if not group or page - first + 1 >= len(layers):
                    continue
                found = continuations(
                    (row for row, _ in group.values()), page, layers[page - first], layers[page - first + 1]
                )
                distant = long_comments(
                    (row for row, _ in group.values()), page, layers[page - first : page - first + 4]
                )
                found.update({key: match.end_page for key, match in distant.items()})
                result.update(found)
                for point, (_, token) in group.items():
                    if len(known) < 20_000:
                        known[token] = found.get(point)
        return result


def source_metadata(doc, pdf):
    """Метаданные выдачи вычисляются для текущего текста, в сам документ не записываются."""
    items = doc["items"]
    boundaries = passage_boundaries(items, pdf)
    spans = _spans(pdf, items, doc["pages"])
    for row in items:
        key = row["id"]
        end = boundaries.get(key, {}).get("page")
        if end and row["page"] < end <= doc["pages"]:
            spans[key] = max(spans.get(key, 0), end)
    return {"section_boundaries": boundaries, "continuations": spans}
