"""Чтение текста из документов и, при явной настройке, через Apache Tika."""

import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx

from ..config import settings

MEDIA_TYPES = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
}

# Экранирование Markdown: «2011\.» в выгрузке Google Docs означает «2011.»
_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!<>|~])")

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ReadError(ValueError):
    pass


def media_type(file_name: str) -> str:
    return MEDIA_TYPES.get(Path(file_name).suffix.lower(), "application/octet-stream")


def decode_text(data: bytes) -> str:
    """UTF-8, UTF-16 с BOM или cp1251. Переводы строк приводятся к LF."""
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1251")
    except UnicodeDecodeError:
        raise ReadError("Проверьте кодировку текста") from None
    if "\x00" in text or "\ufffd" in text or not text.strip():
        raise ReadError("Проверьте содержимое и кодировку текста")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, OSError):
        raise ReadError("Повреждённый или зашифрованный DOCX") from None
    if any(node.tag in {_W + "drawing", _W + "pict", _W + "object", _W + "altChunk"} for node in root.iter()):
        raise ReadError("В DOCX есть изображения или вложения. Проверьте их и сохраните полный текст в TXT")
    paragraphs = []
    for p in root.iter(_W + "p"):
        parts = []
        for node in p.iter():
            if node.tag == _W + "t":
                parts.append(node.text or "")
            elif node.tag == _W + "tab":
                parts.append("\t")
            elif node.tag == _W + "br":
                parts.append("\n")
        paragraphs.append("".join(parts))
    text = "\n".join(paragraphs)
    if not text.strip() or "\ufffd" in text:
        raise ReadError("В DOCX отсутствует читаемый текст")
    return text


def _pdf_page(page):
    # У скана может быть текстовый колонтитул. Не считаем его содержимым страницы.
    area = float(page.mediabox.width * page.mediabox.height)
    objects = page["/Resources"].get("/XObject")
    raster_area = 0.0

    def inspect(operator, operands, matrix, _):
        nonlocal raster_area
        if operator == b"INLINE IMAGE" or (
            operator == b"Do" and objects is not None and objects.get_object()[operands[0]].get("/Subtype") == "/Image"
        ):
            raster_area += abs(matrix[0] * matrix[3] - matrix[1] * matrix[2])

    text = page.extract_text(visitor_operand_before=inspect)
    if raster_area >= area / 2 or not any(c.isalpha() for c in text) or "\ufffd" in text:
        raise ValueError
    return text


def read_pdf(data: bytes) -> str:
    """Извлекаем текст каждой страницы без сети и без пропуска сканов."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted or not reader.pages:
            raise ValueError
        texts = []
        for number, page in enumerate(reader.pages, 1):
            try:
                texts.append(_pdf_page(page))
            except Exception:  # noqa: BLE001 — сохраняем номер страницы при любой ошибке библиотеки
                raise ReadError(f"Проверьте текстовый слой PDF на странице {number}") from None
        return "\n\n".join(texts)
    except ReadError:
        raise
    except Exception:  # noqa: BLE001 — повреждённые PDF вызывают также ошибки вне иерархии PyPdfError
        raise ReadError("Проверьте текстовый слой каждой страницы PDF") from None


def _tika_text(data: bytes) -> str:
    try:
        resp = httpx.put(
            f"{settings.tika_url.rstrip('/')}/tika",
            content=data,
            headers={"Accept": "text/plain; charset=UTF-8"},
            timeout=60,
            trust_env=False,
        )
        resp.raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ReadError("Сервис чтения документов недоступен или не смог разобрать файл") from None
    return decode_text(resp.content)


def read_document_text(file_name: str, data: bytes) -> str:
    ext = Path(file_name).suffix.lower()
    if ext in (".txt", ""):
        return decode_text(data)
    if ext == ".md":
        return _MD_ESCAPE.sub(r"\1", decode_text(data))
    if settings.tika_url and ext in (".docx", ".pdf", ".doc", ".rtf"):
        return _tika_text(data)
    if ext == ".docx":
        return read_docx(data)
    if ext == ".pdf":
        return read_pdf(data)
    raise ReadError(f"формат {ext or '(без расширения)'} требует Apache Tika (задайте TIKA_URL)")
