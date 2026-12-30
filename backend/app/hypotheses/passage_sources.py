"""Связь пунктов с листами оригинала для чтения, черновика и повторной сверки."""

from collections import OrderedDict, defaultdict
from hashlib import sha256
from threading import Lock

from .printed_pages import read_layers
from .section_context import passage_boundaries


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
        left = current[-len(last):]
        joint = left + after[:len(last)]
        start = joint.find(last)
        printed = len(left) - start
        if len(last) >= 16 and last not in current and (
            after.count(last) == 1 or (
                start >= 0 and last not in after and printed >= 8 and len(last) - printed >= 16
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
            token = page, sha256(ending.encode()).digest()
            if token not in known:
                pending[page][row["id"]] = (row, token)
            elif known[token]:
                result[row["id"]] = page + 1
        # Ограничиваем объём одновременно читаемого слоя у больших оригиналов.
        while pending:
            first = min(pending)
            last = min(pages, first + 24)
            try:
                layers = read_layers(pdf, first, last)
            except Exception:  # noqa: BLE001 — ошибка слоя не блокирует редактор
                break
            for page in range(first, last):
                group = pending.pop(page, {})
                if not group or page - first + 1 >= len(layers):
                    continue
                found = continuations(
                    (row for row, _ in group.values()), page, layers[page - first], layers[page - first + 1]
                )
                result.update(found)
                for point, (_, token) in group.items():
                    if len(known) < 20_000:
                        known[token] = point in found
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
