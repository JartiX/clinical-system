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


def read_layers(data: bytes, start: int, end: int) -> list[str]:
    """Чтение контекста без растеризации дополнительных страниц."""
    with _lock, pdfium.PdfDocument(data) as document:
        layers = []
        for index in range(max(start, 1) - 1, min(len(document), end)):
            page = document[index]
            try:
                layers.append(_read_layer(page))
            finally:
                page.close()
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
            bitmap = page.render(scale=1900 / max(width, height), draw_annots=False)
            try:
                output = io.BytesIO()
                bitmap.to_pil().convert("RGB").save(output, "JPEG", quality=94)
                return output.getvalue(), layer
            finally:
                bitmap.close()
        finally:
            page.close()
