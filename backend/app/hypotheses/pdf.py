"""Черновой разбор текстовой редакции рекомендаций для ручной вычитки."""

import re
from bisect import bisect_right
from io import BytesIO

from pydantic import ValidationError
from pypdf import PdfReader

from .import_guidelines import MAX_BYTES, Guideline

# Одна пара уровней завершает ровно один пункт. Не угадываем границы по длине строки.
_LEVELS = (
    r"(?:УУР|Уровень\s+убедительности\s+рекомендаци[ий])\s*[:–—−-]?\s*(?P<uur>[ABCАВС])"
    r"\s*(?P<paren>\()?\s*[,;]?\s*(?:УДД|уровень\s+достоверности\s+доказательств)"
    r"\s*[:–—−-]?\s*(?P<udd>[1-5])\b(?(paren)\s*\))[.;]?"
)
_TOKENS = re.compile(
    rf"(?P<grade>{_LEVELS})"
    r"|(?P<broken>\b(?:УУР|УДД|Уровень\s+(?:убедительности|достоверности))\b)"
    r"|(?P<comment>\bКомментар(?:ий|ии)\b[ :–—-]*)"
    r"|^(?P<start>(?:\d+(?:\.\d+)*[.)] +)?(?:не +)?рекоменд(?:у(?:ется|ются)|ован[оыа]?)\b"
    r"|[•●▪]|[–—−-] +)"
    r"|^(?P<number>\d{1,2}(?:\.\d{1,2}){0,4})\.? +(?P<section>[^\n]+)"
    r"|^(?P<end>Список литературы|Критерии оценки качества|Приложение [АA] *1)\b",
    re.IGNORECASE | re.MULTILINE,
)


def _pages(data: bytes) -> list[str]:
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Нужен текстовый PDF размером до 16 МиБ")
    try:
        reader = PdfReader(BytesIO(data), strict=True)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 1000:
            raise ValueError
        pages = []
        size = 0
        for page in reader.pages:
            text = page.extract_text() or ""
            size += len(text)
            if size > 4_000_000:
                raise ValueError
            pages.append(text)
    except Exception:  # noqa: BLE001 — библиотека выдаёт разнородные ошибки при повреждении PDF
        raise ValueError("Не удалось прочитать PDF. Проверьте формат, защиту и объём документа") from None
    for n, page in enumerate(pages, 1):
        lines = [" ".join(line.split()) for line in page.splitlines() if line.strip()]
        if lines and lines[-1] == str(n):
            lines.pop()
        if not any(c.isalpha() for c in page) or "\ufffd" in page or "\x00" in page:
            raise ValueError(f"Страница {n}: нужен читаемый текстовый слой PDF. Сканы не поддерживаются")
        # Строки оглавления не открывают раздел и не завершают основной текст.
        pages[n - 1] = "\n".join(line for line in lines if not re.search(r"\.{3,} *\d+$", line))
    return pages


def _items(pages: list[str]) -> list[dict]:
    offsets = [0]
    for page in pages:
        offsets.append(offsets[-1] + len(page) + 1)
    text = "\n".join(pages)
    items = []
    section = None
    start = comment = after = None
    for token in _TOKENS.finditer(text):
        page = bisect_right(offsets, token.start())
        error = f"Страница {page}: не удалось однозначно разделить пункты, комментарии и уровни УУР/УДД"
        is_note = after is not None
        if comment is not None:
            value = " ".join(text[comment : token.start()].split())
            if not value:
                raise ValueError(error)
            items[-1]["comment"] = value
            comment = None
        if after is not None and text[after : token.start()].strip():
            raise ValueError(error)
        after = None
        if token["broken"]:
            raise ValueError(error)
        if token["grade"]:
            if start is None or section is None:
                raise ValueError(error)
            value = " ".join(text[start : token.start()].split())
            if not re.search(r"[а-яёa-z]", value, re.IGNORECASE) or re.search(r"[•●▪]", value[1:]):
                raise ValueError(error)
            items.append(
                {
                    "id": f"K{len(items) + 1:03d}",
                    "section_no": section["number"],
                    "section": section["section"],
                    "page": bisect_right(offsets, start),
                    "text": value,
                    "comment": "",
                    "uur": token["uur"].upper().translate(str.maketrans("АВС", "ABC")),
                    "udd": int(token["udd"]),
                }
            )
            start, after = None, token.end()
        elif start is not None:
            raise ValueError(error)
        elif token["end"]:
            break
        elif token["section"]:
            section = token
        elif token["start"]:
            start = token.start()
        elif token["comment"]:
            if not is_note:
                raise ValueError(error)
            comment = token.end()
    else:
        if start is not None or (after is not None and text[after:].strip()):
            raise ValueError("Проверьте границы последнего пункта и уровни УУР/УДД")
        if comment is not None:
            items[-1]["comment"] = " ".join(text[comment:].split())
            if not items[-1]["comment"]:
                raise ValueError("Отсутствует текст комментария к последнему пункту")
    if not items:
        raise ValueError("Не найдены пункты с номером раздела и уровнями УУР/УДД")
    return items


def parse_pdf(data: bytes, code: str, title: str, version: str) -> dict:
    """Сформировать черновик без записи в библиотеку и без определения редакции по тексту."""
    pages = _pages(data)
    items = _items(pages)
    try:
        doc = Guideline(
            id=code, title=title, version=version, source_file=code + ".pdf", pages=len(pages), items=items
        )
    except ValidationError:
        raise ValueError("Проверьте код КР, название, редакцию и число пунктов") from None
    if "\\u0000" in doc.model_dump_json():
        raise ValueError("Недопустимый символ в КР")
    return doc.model_dump(exclude_none=True)
