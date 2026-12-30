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
_NS = {
    "w": _W[1:-1],
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "wp14": "http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing",
    "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "v": "urn:schemas-microsoft-com:vml",
    "w10": "urn:schemas-microsoft-com:office:word",
}
# Неизвестные элементы и атрибуты, в том числе ссылки на части документа, запрещены.
_SHAPE_TAGS = {
    f"{{{_NS[prefix]}}}{name}": set(attributes.split())
    for prefix, names, attributes in (
        ("mc", "AlternateContent Choice Fallback", "Requires"),
        ("w", "drawing pict", ""),
        ("wp", "inline extent effectExtent docPr", "distT distB distL distR cx cy l t r b id name"),
        ("wp14", "sizeRelH pctWidth", "relativeFrom"),
        ("a", "graphic graphicData xfrm off ext prstGeom avLst", "uri x y cx cy prst"),
        ("a", "solidFill srgbClr ln noFill lnRef fillRef effectRef fontRef", "val w idx"),
        ("wps", "wsp cNvSpPr nvSpPr cNvPr spPr style bodyPr", "id name"),
        ("v", "rect", "id ID path style fillcolor stroked {urn:schemas-microsoft-com:office:office}allowincell"),
        ("v", "fill", "type color2 {urn:schemas-microsoft-com:office:office}detectmouseclick"),
        ("v", "stroke", "color joinstyle endcap"),
        ("w10", "wrap", "type"),
    )
    for name in names.split()
}
_SINGLE_SHAPES = (
    "mc:Choice", "mc:Fallback", "w:drawing", "w:pict", "wp:inline", "wp:extent",
    "a:graphicData", "wps:wsp", "wps:spPr", "a:xfrm", "a:ext", "a:prstGeom", "v:rect",
)
_VML_STYLE = {
    "width", "height", "position", "margin-left", "margin-top", "mso-wrap-style",
    "v-text-anchor", "mso-position-horizontal", "mso-position-vertical",
}
_EMU_PER_PT = 12700
_ROUNDING = _EMU_PER_PT // 10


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


def _fallback_matches(rect, width, height):
    """Резервная фигура VML допустима только как копия той же тонкой полосы."""
    path = rect.get("path")
    if path and not re.fullmatch(r"m0,0l(-?\d+),0l\1,(-?\d+)l0,\2xe", path):
        return False
    style = {}
    for item in rect.get("style", "").strip(";").split(";"):
        key, _, value = item.strip().partition(":")
        if key in style or key not in _VML_STYLE or not re.fullmatch(r"-?\d+(?:\.\d+)?pt|[a-zA-Z-]+", value):
            return False
        style[key] = value
    for key in ("margin-left", "margin-top"):
        offset = style.get(key, "0pt")
        if not offset.endswith("pt") or abs(float(offset[:-2])) * _EMU_PER_PT > height + _ROUNDING * 2:
            return False
    for key, expected in (("width", width), ("height", height)):
        size = style.get(key, "")
        if not size.endswith("pt") or not size[0].isdigit():
            return False
        # При переводе в типографские пункты редактор округляет размер.
        if abs(float(size[:-2]) * _EMU_PER_PT - expected) > _ROUNDING:
            return False
    return True


def _separator(p):
    """Разрешаем только пустой абзац с одной парой DrawingML и резервного VML."""
    alt = p.find("w:r/mc:AlternateContent", _NS)
    if alt is None or p.find(".//w:t", _NS) is not None:
        return ()
    if [n.tag for n in p if n.tag != _W + "pPr"] != [_W + "r"] or [
        n for n in p.find(_W + "r") if n.tag != _W + "rPr"
    ] != [alt]:
        return ()
    for node in alt.iter():
        allowed = _SHAPE_TAGS.get(node.tag)
        if allowed is None or node.attrib.keys() - allowed or (node.tail or "").strip():
            return ()
        value = (node.text or "").strip()
        if value and not (node.tag == f"{{{_NS['wp14']}}}pctWidth" and value.isdecimal()):
            return ()
    drawing = alt.find("mc:Choice/w:drawing", _NS)
    pict = alt.find("mc:Fallback/w:pict", _NS)
    if drawing is None or pict is None:
        return ()
    inline = drawing.find("wp:inline", _NS)
    rect = pict.find("v:rect", _NS)
    if inline is None or rect is None or any(v != "0" for v in inline.attrib.values()):
        return ()
    for tag in _SINGLE_SHAPES:
        if len(alt.findall(".//" + tag, _NS)) != 1:
            return ()
    graphic = inline.find("a:graphic/a:graphicData", _NS)
    if graphic is None or graphic.get("uri") != _NS["wps"]:
        return ()
    shape = graphic.find("wps:wsp/wps:spPr", _NS)
    if shape is None or shape.find("a:prstGeom[@prst='rect']", _NS) is None:
        return ()
    if any(
        v != "0"
        for tag in ("wp:effectExtent", "a:off", "a:ln")
        for n in alt.findall(".//" + tag, _NS)
        for v in n.attrib.values()
    ):
        return ()
    extent = inline.find("wp:extent", _NS)
    inner = shape.find("a:xfrm/a:ext", _NS)
    if extent is None or inner is None:
        return ()
    try:
        width, height = int(extent.get("cx", "")), int(extent.get("cy", ""))
        if not (0 < height <= 3 * _EMU_PER_PT and width >= 20 * height):
            return ()
        if any(abs(int(inner.get(k, "")) - size) > _ROUNDING for k, size in (("cx", width), ("cy", height))):
            return ()
        return (drawing, pict) if _fallback_matches(rect, width, height) else ()
    except (ValueError, OverflowError):
        return ()


def read_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
            payload = any(n.lower().startswith(("word/media/", "word/embeddings/")) for n in z.namelist())
    except (zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, OSError):
        raise ReadError("Повреждённый или зашифрованный DOCX") from None
    graphics = {
        n for n in root.iter() if n.tag in {_W + "drawing", _W + "pict", _W + "object", _W + "altChunk"}
    }
    if graphics and (payload or graphics - {n for p in root.iter(_W + "p") for n in _separator(p)}):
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
