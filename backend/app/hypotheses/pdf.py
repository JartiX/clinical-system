"""Черновой разбор текстовой редакции рекомендаций для ручной вычитки."""

import re
from bisect import bisect_right
from io import BytesIO

from pydantic import ValidationError
from pypdf import PdfReader

from .import_guidelines import MAX_BYTES, Guideline
from .printed_pages import read_layers
from .recognition import SUSPECT_WORD
from .section_context import _contents, is_reference

# Обе оценки должны быть напечатаны рядом. Цифра в начале следующего
# раздела (например, 3.1.2) не заменяет отсутствующий уровень.
_UUR = r"(?:УУР|Уровень\s+убедительности\s+рекомендаци[ий](?:\s*\(УУР\))?)"
_UDD = r"(?:УДД|Уровень\s+достоверности\s+(?:доказательств|рекомендаци[ий])(?:\s*\(УДД\))?)"
_SEP = r"(?:\s*[:=–—−-])?\s*"
_JOIN = r"(?:\s*[.,;])?\s*"
_LETTER = r"[ABCАВС]\b"
_DIGIT = r"(?!^[1-5]\.? +(?-i:[А-ЯЁA-Z]))[1-5]\b(?![.,]\d)"
_LEVELS = (
    rf"{_UUR}{_SEP}(?P<uur>{_LETTER}){_JOIN}(?P<paren>\(\s*)?"
    rf"{_UDD}{_SEP}(?P<udd>{_DIGIT})(?(paren)\s*\))"
    rf"|{_UDD}{_SEP}(?P<first_udd>{_DIGIT}){_JOIN}{_UUR}{_SEP}(?P<last_uur>{_LETTER})"
)
# Отсутствие цифры видно в оригинале только при явной пустой скобке
# либо перед новым нумерованным разделом после полной подписи УДД.
_NOT_STATED = (
    rf"{_UUR}{_SEP}(?P<unstated_uur>{_LETTER}){_JOIN}\(\s*{_UDD}"
    r"(?:[ \t]*\)[.;]?|(?=\n\d{1,2}(?:\.\d{1,2})+\.? +(?-i:[А-ЯЁA-Z])))"
)
_TOKENS = re.compile(
    rf"(?P<grade>(?P<wrap>\(\s*)?\b(?:{_LEVELS}|{_NOT_STATED})(?(wrap)\s*\))[.;]?)"
    rf"|(?P<broken>\b(?:{_UUR}(?:{_SEP}{_LETTER}{_JOIN}\(?\s*{_UDD})?|{_UDD})\b)"
    r"|^(?:\d{1,2}\. *)?(?P<end>Список литературы|Критерии оценки качества|Приложение [АA] *1)\b"
    r"|^(?P<number>\d{1,2}(?:\.\d{1,2}){0,4})(?:\. *| +)"
    r"(?!(?:не +)?рекоменд(?:у|ован)|[^\n]*\b(?:УУР|УДД|уровень убедительности)\b)"
    r"(?P<section>(?-i:[А-ЯЁA-Z])[^\n]*)"
    r"|(?P<gap>\x00)",
    re.IGNORECASE | re.MULTILINE,
)
_COMMENT = re.compile(r"^Комментар(?:ий|ии)\b(?:[ \t]*[.:;]|[ \t]*[–—-](?=\s))?[ \t]*", re.IGNORECASE)
_ACTION = re.compile(r"\b(?:не\s+)?рекоменд(?:у(?:ется|ются)|ован[оыа]?)\b", re.IGNORECASE)
_BULLET = re.compile(r"[•●▪]")
_DASH = re.compile(r"^[–—−-] +", re.MULTILINE)
_NUMBERED = re.compile(r"^\d+(?:\.\d+)*[.)] +(?=(?:не +)?рекоменд)", re.IGNORECASE | re.MULTILINE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])|(?<=:)\n(?=[А-ЯЁA-Z])")
_NEW_POINT = re.compile(r"^(?:[•●▪] *(?=[А-ЯЁA-Z])|(?:Не +)?Рекоменд(?:у(?:ется|ются)|ован[оыа]?)\b)", re.MULTILINE)
_TOC = re.compile(r"\.{3,} *\d+$")
_WRAP = re.compile(r"\b([а-яё]+)-\n([а-яё]+)\b", re.IGNORECASE)
_LABEL_WORDS = {
    "уровень", "убедительности", "достоверности", "доказательств",
    "рекомендации", "рекомендаций", "комментарий", "комментарии",
}


def _pages(data: bytes) -> list[str]:
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Нужен текстовый PDF размером до 16 МиБ")
    try:
        reader = PdfReader(BytesIO(data), strict=True)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 1000:
            raise ValueError
        return read_layers(data, 1, len(reader.pages), reader=reader)
    except Exception:  # noqa: BLE001 — библиотека выдаёт разнородные ошибки при повреждении PDF
        raise ValueError("Не удалось прочитать PDF. Проверьте формат, защиту и объём документа") from None


def _flat(value: str) -> str:
    return " ".join(value.split())


def _unbreak_label(match):
    word = match[1] + match[2]
    return word if word.casefold() in _LABEL_WORDS or _ACTION.fullmatch(word) else match[0]


def _prepare(pages):
    roots = {}
    cleaned = []
    for n, page in enumerate(pages, 1):
        if not page:
            cleaned.append("\x00")
            continue
        page = re.sub(r"(?<=\w)\x02(?=\w)", "-", page).replace("\u00ad", "")
        lines = [_flat(line) for line in page.splitlines() if line.strip()]
        for edge in (0, -1):
            if lines and lines[edge] == str(n) and not (
                edge == -1 and len(lines) > 1 and re.search(_UDD + _SEP + "$", lines[-2], re.IGNORECASE)
            ):
                lines.pop(edge)
        # В оглавлении есть и номер раздела, и заголовки конца документа.
        # Сохраняем подсказки для отличия оглавленных разделов от нумерации списка.
        if sum(bool(_TOC.search(line)) for line in lines) >= 2 and not re.search(_LEVELS, page, re.IGNORECASE):
            for line in lines:
                if title := re.match(r"(\d{1,2})\. *([А-ЯЁA-Z][^.]+)", line):
                    roots[title[1]] = title[2].strip().casefold()[:15]
            cleaned.append("")
        else:
            body = "\n".join(line for line in lines if not _TOC.search(line))
            cleaned.append(_WRAP.sub(_unbreak_label, body))
    return cleaned, roots


def _heading(text, token, contents):
    """Продолжение заголовка может занимать несколько строк, в том числе на следующем листе."""
    end = token.end()
    title = token["section"]
    while end < len(text) and not title.endswith((".", "!", "?", ":")):
        stop = text.find("\n", end + 1)
        line = text[end + 1 : stop if stop >= 0 else None]
        if not line or not line[0].islower() or _ACTION.search(line):
            break
        if line.endswith(".") and not any(
            number == token["number"] and printed.startswith(title + " " + line)
            for number, printed, _ in contents
        ):
            break
        title += " " + line
        end += len(line) + 1
    return (token["number"], title), end


def _start(block):
    """Найти начало пункта перед парой оценок, не захватив комментарий к предыдущему."""
    note = _COMMENT.match(block)
    bullets = list(_BULLET.finditer(block))
    numbers = list(_NUMBERED.finditer(block))
    actions = list(_ACTION.finditer(block))
    if numbers and (not bullets or numbers[-1].start() > bullets[-1].start()):
        return numbers[-1].start()
    if bullets and not note:
        return bullets[-1].start()
    if actions:
        action = actions[-1].start()
        position = 0
        for match in _SENTENCE.finditer(block, 0, action + 1):
            position = match.end()
        if bullets:
            last = bullets[-1].start()
            # Комментарий иногда сам содержит маркированный список. После
            # него рекомендация может начинаться с нового предложения без маркера.
            if position <= last or _ACTION.search(block, last, position):
                return last
        if note and not position:
            return None
        return position
    if bullets:
        return bullets[-1].start()
    if dash := _DASH.search(block):
        return dash.start()
    return None


def _inspect(pages: list[str]) -> tuple[list[dict], list[dict]]:
    contents = list(_contents(pages[:10]))
    pages, roots = _prepare(pages)
    offsets = [0]
    for page in pages:
        offsets.append(offsets[-1] + len(page) + 1)
    text = "\n".join(pages)
    items, issues = [], []
    section = previous = None
    cursor = 0

    def problem(pos, reason, quote=""):
        issue = {"page": bisect_right(offsets, pos), "reason": reason}
        if quote.strip():
            issue["quote"] = _flat(quote.replace("\x00", ""))[:550]
        issues.append(issue)

    def check_spelling(pos, block):
        # Заменять сомнительный знак по догадке нельзя. Сохраняем исходную
        # строку и показываем один пример для сверки на каждой затронутой странице.
        seen = set()
        for match in SUSPECT_WORD.finditer(block):
            page = bisect_right(offsets, pos + match.start())
            if page not in seen:
                problem(pos + match.start(), "source", block[max(0, match.start() - 60):match.end() + 60])
                seen.add(page)

    def remainder(pos, block):
        """Комментарий заканчивается у начала нового пункта, а не у его оценки."""
        if not block:
            return
        if note := _COMMENT.match(block):
            if extra := _NEW_POINT.search(block, note.end()):
                problem(pos + extra.start(), "missing", block[extra.start():])
                block = block[:extra.start()]
            comment = block[note.end():].strip()
            if previous is not None and comment:
                previous["comment"] = _flat(comment)
                check_spelling(pos, block)
            else:
                problem(pos, "boundary", block)
        elif previous is not None and is_reference(_flat(block)):
            # Сохраняем отсылку дословно. При чтении и сопоставлении она будет
            # отделена как контекст, а не как пояснение к предыдущему пункту.
            previous["comment"] = _flat(block)
        elif previous is not None or (section and (_ACTION.match(block) or _BULLET.match(block))):
            problem(pos, "boundary", block)

    for token in _TOKENS.finditer(text):
        if token.start() < cursor:
            continue
        if token["number"] in roots and not token["section"].casefold().startswith(roots[token["number"]]):
            continue
        if token["end"] and not items:
            continue
        raw = text[cursor:token.start()]
        pos = cursor + len(raw) - len(raw.lstrip())
        block = raw.strip()
        if token["wrap"] and _COMMENT.match(block) and _start(block) is None:
            # Ссылка на уровень внутри пояснения, а не окончание новой рекомендации.
            continue
        if token["broken"]:
            if not section and not items:
                continue
            start = _start(block)
            if start is not None:
                remainder(pos, block[:start].strip())
            problem(token.start(), "metadata", block[start or 0:][-340:] + " " + text[token.start():token.end()+20])
            previous = None
            cursor = token.end()
            continue
        cursor = token.end()
        if not token["grade"]:
            remainder(pos, block)
            previous = None
            if token["gap"]:
                section = None
            elif token["end"]:
                break
            else:
                section, cursor = _heading(text, token, contents)
            continue

        start = _start(block)
        if not section or start is None:
            problem(pos, "source" if not section else "boundary", block[-450:] + " " + token[0])
            previous = None
            continue
        prefix, body = block[:start].strip(), block[start:]
        remainder(pos, prefix)
        if not re.search(r"[а-яёa-z]", body, re.IGNORECASE):
            problem(pos + start, "boundary", body)
            previous = None
            continue
        check_spelling(pos + start, body)
        item = {
            "id": f"K{len(items) + 1:03d}",
            "section_no": section[0],
            "section": section[1],
            "page": bisect_right(offsets, pos + start),
            "text": _flat(body),
            "comment": "",
            "uur": (token["uur"] or token["last_uur"] or token["unstated_uur"]).upper().translate(
                str.maketrans("АВС", "ABC")
            ),
            "udd": "not_stated" if token["unstated_uur"] else int(token["udd"] or token["first_udd"]),
        }
        if previous and _DASH.match(body) and (
            previous.get("continues") or re.search(r":\s*[–—−-] ", previous["text"])
            or re.match(r"[–—−-] +(?:или|либо)\b", body, re.IGNORECASE)
        ):
            item["continues"] = previous.get("continues", previous["id"])
        items.append(item)
        previous = item
    else:
        raw = text[cursor:]
        remainder(cursor + len(raw) - len(raw.lstrip()), raw.strip())
    issues.extend({"page": n, "reason": "unreadable"} for n, value in enumerate(pages, 1) if value == "\x00")
    issues.sort(key=lambda i: i["page"])
    return items, issues


def inspect_pdf(data: bytes) -> tuple[int, list[dict], list[dict]]:
    """Вернуть распознанные пункты и отдельные места для сверки с оригиналом."""
    pages = _pages(data)
    items, issues = _inspect(pages)
    if not items and not issues:
        issues.append({"page": 1, "reason": "missing"})
    return len(pages), items, issues


def parse_pdf(data: bytes, code: str, title: str, version: str) -> dict:
    """Сформировать черновик без записи в библиотеку и без определения редакции по тексту."""
    pages, items, issues = inspect_pdf(data)
    if issues:
        first = issues[0]
        if first["reason"] == "unreadable":
            raise ValueError(f"Страница {first['page']}: нужен читаемый текстовый слой PDF")
        raise ValueError(f"Страница {first['page']}: проверьте границы пунктов, разделы и уровни УУР/УДД в PDF")
    try:
        doc = Guideline(id=code, title=title, version=version, source_file=code + ".pdf", pages=pages, items=items)
    except ValidationError:
        raise ValueError("Проверьте код КР, название, редакцию и число пунктов") from None
    if "\\u0000" in doc.model_dump_json():
        raise ValueError("Недопустимый символ в КР")
    return doc.model_dump(exclude_none=True)
