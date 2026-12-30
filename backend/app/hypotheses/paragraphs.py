"""Подсказки о переходах от курсивного комментария к обычному тексту PDF."""

import ctypes
import re
from collections import OrderedDict, defaultdict
from hashlib import sha256

import pypdfium2 as pdfium

from .printed_pages import _lock

# В кэше нет исходных абзацев. Ключом служит хеш файла, не размер редакции.
_cache: OrderedDict[bytes, dict] = OrderedDict()
_SIZE = 18


def _anchor(value):
    letters = re.sub(r"[\W_]", "", value.lower())[:_SIZE]
    return sha256(letters.encode()).digest() if len(letters) == _SIZE else None


def _italic(text, position):
    flags = ctypes.c_int()
    if not pdfium.raw.FPDFText_GetFontInfo(text, position, None, 0, ctypes.byref(flags)):
        return None
    return bool(flags.value & 64)


def _transitions(document):
    starts = defaultdict(set)
    previous = False
    size = 0
    for number in range(1, len(document) + 1):
        page = document[number - 1]
        try:
            layer = page.get_textpage()
            try:
                body = layer.get_text_range()
                size += len(body)
                if size > 4_000_000:
                    return {}
                if len(body) != layer.count_chars() or not any(c.isalpha() for c in body):
                    previous = False
                    continue
                for line in re.finditer(r"[^\r\n]+", body):
                    value = line[0].strip()
                    if not value or value == str(number):
                        continue
                    offset = line.start() + len(line[0]) - len(line[0].lstrip())
                    if (
                        previous
                        and value[0].isupper()
                        and _italic(layer, offset) is False
                        and (anchor := _anchor(value))
                    ):
                        starts[anchor].add(number)
                    last = value.rstrip(".,;:!?)]» ")
                    previous = bool(
                        last
                        and value.endswith((".", "!", "?", "]"))
                        and _italic(layer, offset + len(last) - 1)
                    )
            finally:
                layer.close()
        finally:
            page.close()
    return dict(starts)


def transitions(data):
    """Отсутствие сведений о шрифте не должно мешать чтению и не доказывает границу."""
    if not data:
        return {}
    key = sha256(data).digest()
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
        try:
            with pdfium.PdfDocument(data) as document:
                result = _transitions(document)
        except (pdfium.PdfiumError, ValueError, IndexError, AttributeError):
            result = {}
        _cache[key] = result
        if len(_cache) > 16:
            _cache.popitem(last=False)
        return result


def context_start(comment, page, starts):
    """Возвращать смещение в текущей строке, а не сохранённое до ручной правки."""
    if not starts:
        return None
    found = {}
    for match in re.finditer(r"(?<=[.!?\]])\s+(?=[А-ЯЁA-Z])", comment):
        pages = starts.get(_anchor(comment[match.end() : match.end() + 96]), ())
        nearby = [p for p in pages if page <= p <= page + 3]
        if len(nearby) == 1:
            # Заголовок может начинаться так же, как следующий за ним абзац.
            # При повторе всей вводной фразы граница уже не однозначна.
            phrase = re.split(r"[.!?]", comment[match.end() : match.end() + 96], maxsplit=1)[0].strip()
            if phrase in found:
                return None
            found[phrase] = match.start(), nearby[0]
    return next(iter(found.values()), None)
