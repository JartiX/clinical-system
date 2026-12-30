"""Локализация подписи УУР и УДД на уже разрешённых изображениях страниц."""

import io
import re
from contextlib import ExitStack, closing
from dataclasses import dataclass

import pypdfium2 as pdfium
from PIL import Image

from .point_splitting import _GRADE_LETTERS, _LEVELS
from .printed_pages import _lock


@dataclass(frozen=True)
class GradeArea:
    pages: list[dict]
    images: list[bytes]
    printed: dict


def compact(value):
    return "".join(value.replace("\x02", "-").split())


def _crop(image, top, bottom):
    with Image.open(io.BytesIO(image)) as original:
        part = original.crop((0, int(top * original.height), original.width, round(bottom * original.height)))
        output = io.BytesIO()
        part.save(output, "JPEG", quality=96)
        return output.getvalue()


def page_lines(sheet, number):
    """Строки текстового слоя и вертикальные границы относительно изображения."""
    if sheet.get_rotation():
        return []
    with closing(sheet.get_textpage()) as layer:
        count = layer.count_chars()
        if not 0 < count <= 100_000:
            return []
        raw = layer.get_text_range()
        height = sheet.get_height()
        if not raw.strip() or len(raw) != count or not 1 <= height <= 14400:
            return []
        rows = []
        for line in re.finditer(r"[^\r\n]+", raw):
            text = line[0].strip()
            if not text or text == str(number):
                continue
            offset = line.start() + len(line[0]) - len(line[0].lstrip())
            # Середина строки может попасть на пробел с нулевой высотой.
            positions = {0, len(text) // 2, len(text) - 1}
            boxes = [layer.get_charbox(offset + i) for i in positions if not text[i].isspace()]
            low, high = min(box[1] for box in boxes), max(box[3] for box in boxes)
            rows.append((text, 1 - high / height, 1 - low / height))
        return rows


def _locate(pdf, page, images, body):
    # Используем только листы первого запроса. Для пустого или неоднозначного
    # слоя повторная сверка возможна на том же полном изображении.
    with _lock, ExitStack() as stack:
        doc = stack.enter_context(pdfium.PdfDocument(pdf))
        lines, boxes = [], []
        for index in range(len(images)):
            sheet = stack.enter_context(closing(doc[page + index - 1]))
            rows = page_lines(sheet, page + index)
            if not rows:
                return None
            for text, top, bottom in rows:
                boxes.append((index, top, bottom))
                lines.append(text)
    if not lines:
        return None
    target = compact(body).lstrip("•●▪")
    combined = "".join(map(compact, lines))
    start = combined.find(target)
    if len(target) < 12 or start < 0 or combined.rfind(target) != start:
        return None
    ends, total = [], 0
    for line in lines:
        total += len(compact(line))
        ends.append(total)
    first = next(i for i, end in enumerate(ends) if end > start)
    last = next(i for i, end in enumerate(ends) if end >= start + len(target))
    if boxes[first][0] != 0 or start + len(target) != ends[last]:
        return None
    first_grade = last + 1
    label = ""
    printed = {}
    for i in range(first_grade, min(len(lines), first_grade + 5)):
        if i > first_grade and re.match(r"^(?:[•●▪]|\d+\.(?=\d|\s+[А-ЯЁ])|Комментар)", lines[i]):
            break
        label = (label + " " + lines[i]).strip()
        if grade := _LEVELS.fullmatch(label):
            printed = {"uur": grade["uur"].upper().translate(_GRADE_LETTERS), "udd": grade["udd"]}
            last = i
            break
        if re.search(
            r"(?:доказательств|достоверности рекомендаци[ий]|УДД)\s*\)?[.;]?$", label, re.IGNORECASE
        ):
            # Цифра может быть напечатана отдельной строкой или на следующем листе.
            if (
                ")" not in label
                and i + 1 < len(lines)
                and re.fullmatch(r"[–—−: -]*[1-5]\s*\)?[.;]?", lines[i + 1])
            ):
                continue
            if re.match(r"(Уровень убедительности|УУР)", label, re.IGNORECASE):
                last = i
            break
    if last < first_grade:
        return None
    areas, crops = [], []
    for index in range(boxes[last][0] + 1):
        bounds = [(top, bottom) for n, top, bottom in boxes[first : last + 1] if n == index]
        top, bottom = min(x for x, _ in bounds), max(y for _, y in bounds)
        if not 0 <= top < bottom <= 1:
            return None
        top, bottom = max(0, top - 0.012), min(1, bottom + 0.018)
        # Оставляем свободное место под строкой оценки, не захватывая следующий пункт.
        if last + 1 < len(boxes) and boxes[last + 1][0] == index:
            edge = boxes[last + 1][1]
            if edge > boxes[last][2]:
                bottom = min(bottom, (edge + boxes[last][2]) / 2)
        areas.append({"page": page + index, "top": top, "bottom": bottom})
        crops.append(_crop(images[index], top, bottom))
    return GradeArea(areas, crops, printed)


def grade_area(pdf, page, images, body):
    try:
        found = _locate(pdf, page, images, body)
    except Exception:  # noqa: BLE001 — ошибка слоя не лишает эксперта снимка
        found = None
    return found or GradeArea(
        [{"page": page + i, "top": 0.0, "bottom": 1.0} for i in range(len(images))],
        images,
        {},
    )
