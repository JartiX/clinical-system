"""Рендерим только выбранную страницу, без отправки PDF или его метаданных."""

import io
import threading
from hashlib import sha256
from math import isfinite

import pypdfium2 as pdfium
from pypdf import PdfReader

from ..config import settings
from .import_guidelines import MAX_BYTES, edition_key, read_guidelines

# PDFium не допускает одновременного вызова из нескольких потоков.
_lock = threading.Lock()


def verified_original(pdf: bytes, edition_id: str | None) -> bool:
    """Сверяем с поставленным администратором публичным комплектом, без путей из загрузки."""
    if not edition_id:
        return False
    directory = settings.content_dir / "guidelines"
    for path in directory.glob("KR*.json"):
        source = path.with_suffix(".pdf")
        if path.is_symlink() or source.is_symlink() or not source.is_file():
            continue
        if source.stat().st_size != len(pdf) or len(pdf) > MAX_BYTES:
            continue
        if sha256(source.read_bytes()).digest() != sha256(pdf).digest():
            continue
        if edition_key(read_guidelines(path)[0]) == edition_id:
            return True
    return False


def check_pdf(data: bytes, pages: int) -> None:
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Выберите PDF до 16 МиБ.")
    try:
        if PdfReader(io.BytesIO(data)).is_encrypted:
            raise ValueError
        with _lock, pdfium.PdfDocument(data) as document:
            count = len(document)
    except Exception:  # noqa: BLE001 — ошибки библиотек не выдаём пользователю
        raise ValueError("Нужен читаемый PDF без защиты паролем.") from None
    if not 1 <= count <= 1000 or count != pages:
        raise ValueError(f"В PDF страниц — {count}, в редакции — {pages}. Проверьте оригинал и версию.")


def _read_layer(page) -> str:
    try:
        text = page.get_textpage()
        try:
            return text.get_text_bounded()
        finally:
            text.close()
    except pdfium.PdfiumError:
        # Повреждение слоя не исключает возможность прочесть изображение.
        return ""


def readable(text: str) -> bool:
    return any(c.isalpha() for c in text) and "\ufffd" not in text and "\x00" not in text


def _fallback(reader, index):
    try:
        value = reader.pages[index].extract_text() or ""
    except Exception:  # noqa: BLE001 — повреждение конкретной страницы
        return ""
    return value if readable(value) else ""


def _reader(data, pages):
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted or len(reader.pages) != pages:
        raise ValueError("Не удалось сопоставить страницы PDF")
    return reader


def read_layers(data: bytes, start: int, end: int, *, reader=None) -> list[str]:
    """Чтение контекста без растеризации дополнительных страниц."""
    with _lock, pdfium.PdfDocument(data) as document:
        layers = []
        size = 0
        if reader is not None and len(document) != len(reader.pages):
            raise ValueError("Разные способы чтения PDF дали разное число страниц")
        for index in range(max(start, 1) - 1, min(len(document), end)):
            page = document[index]
            try:
                value = _read_layer(page)
            finally:
                page.close()
            if not readable(value):
                if reader is None:
                    reader = _reader(data, len(document))
                value = _fallback(reader, index)
            size += len(value)
            if size > 4_000_000:
                raise ValueError("Слишком большой объём текстового слоя PDF")
            layers.append(value)
        return layers


def render_page(data: bytes, number: int) -> tuple[bytes, str]:
    with _lock, pdfium.PdfDocument(data) as document:
        if not 1 <= number <= len(document):
            raise ValueError("Страница недоступна")
        page = document[number - 1]
        try:
            width, height = page.get_size()
            if not all(isfinite(x) and 1 <= x <= 14400 for x in (width, height)):
                raise ValueError("Недопустимый размер страницы")
            layer = _read_layer(page)
            if not readable(layer):
                layer = _fallback(_reader(data, len(document)), number - 1)
            bitmap = page.render(scale=1900 / max(width, height), draw_annots=False)
            try:
                output = io.BytesIO()
                bitmap.to_pil().convert("RGB").save(output, "JPEG", quality=94)
                return output.getvalue(), layer
            finally:
                bitmap.close()
        finally:
            page.close()
