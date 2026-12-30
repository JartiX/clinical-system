"""Подтверждение новых пунктов по тексту страницы КР и её продолжения."""

import re
import unicodedata
from itertools import pairwise

_LIMIT = 8
_BULLETS = "•●▪"
_GRADE_LETTERS = str.maketrans("АВС", "ABC")
_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})
_TITLE = re.compile(r"(?P<number>\d{1,2}(?:\.\d{1,2}){0,4})\.? +(?P<title>[А-ЯЁA-Z][^\n]*)")
_LEVELS = re.compile(
    r"(?:УУР|Уровень\s+убедительности\s+рекомендаци[ий])\s*[:–—−-]?\s*(?P<uur>[ABCАВС])"
    r"\s*(?P<paren>\()?\s*[,;]?\s*(?:УДД|уровень\s+достоверности\s+(?:доказательств|(?P<other>рекомендации)))"
    r"\s*[:–—−-]?\s*(?P<udd>[1-5])\b(?![.,]\d)(?(paren)\s*\))[.;]?",
    re.IGNORECASE,
)
_COMMENT = re.compile(r"Комментар(?:ий|ии)\b[ :–—-]*", re.IGNORECASE)
_MARKER = re.compile(r"\b(?:УУР|УДД|Уровень\s+(?:убедительности|достоверности)|Комментар(?:ий|ии))\b", re.IGNORECASE)
_ACTION = re.compile(r"\bрекоменд(?:у(?:ется|ются)|ован[оыа]?)\b", re.IGNORECASE)
_EMPTY_GRADE = re.compile(
    r"Уровень\s+убедительности\s+рекомендаци[ий]\s*[:–—−-]?\s*([ABCАВС])\s*\("
    r"уровень\s+достоверности\s+(?:доказательств|рекомендации)\s*[:–—−-]?\s*\)?[.;]?\s*$",
    re.IGNORECASE,
)


def embedded_points(comment: str) -> list[dict]:
    """Проверяем полные подписи уровней внутри комментария, не переписывая оригинал."""
    parts = []
    previous = 0
    for level in _LEVELS.finditer(comment):
        body = comment[previous:level.start()].rstrip()
        # Уровень в скобках внутри предложения может пояснять ссылку на исследование.
        if not body.endswith((".", "!", "?", "]")):
            previous = level.end()
            continue
        actions = list(_ACTION.finditer(body))
        if actions:
            boundaries = list(re.finditer(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])|[•●▪]\s*", body[:actions[-1].start()]))
            offset = boundaries[-1].end() if boundaries else 0
            start = previous + offset + len(body[offset:]) - len(body[offset:].lstrip())
            end = level.end()
            tail = comment[end:].lstrip()
            # Комментарий после подписи принадлежит этому пункту. Неполную
            # следующую подпись никогда не переносим вместе с ним.
            if (marker := _COMMENT.match(tail)) and not _MARKER.search(tail, marker.end()):
                end = len(comment)
            if start < level.start() and not _COMMENT.match(comment, start):
                parts.append({
                    "start": start, "end": end, "text": comment[start:end],
                    "body": comment[start:level.start()].strip(),
                    "comment": comment[level.end():end].strip(),
                    "uur": level["uur"].upper().translate(_GRADE_LETTERS), "udd": int(level["udd"]),
                })
        previous = level.end()
    missing = _EMPTY_GRADE.search(comment, previous)
    if missing:
        body = comment[previous:missing.start()].rstrip()
        action = list(_ACTION.finditer(body))
        if action and body.endswith((".", "]")):
            boundaries = list(re.finditer(
                r"(?<=[.!?»])\s+(?=[А-ЯЁA-Z])|[•●▪]\s*", body[:action[-1].start()]
            ))
            offset = boundaries[-1].end() if boundaries else 0
            start = previous + offset + len(body[offset:]) - len(body[offset:].lstrip())
            if not _COMMENT.match(comment, start):
                if parts:
                    prior = parts[-1]
                    prior["comment"] = comment[prior["end"]:start].strip()
                    prior["end"] = start
                    prior["text"] = comment[prior["start"]:start]
                parts.append({
                    "start": start, "end": len(comment), "text": comment[start:],
                    "body": comment[start:missing.start()].strip(), "comment": "",
                    "uur": missing[1].upper().translate(_GRADE_LETTERS), "udd": "not_stated",
                })
    return parts


def split_comment(item: dict, pages: list[int] | None = None) -> dict | None:
    """Вернуть готовую разметку либо оставить неясную границу на сверку."""
    comment = item["comment"]
    parts = embedded_points(comment)
    if not parts or item.get("continues"):
        return None
    if pages and len(pages) != len(parts):
        return None
    before = comment[:parts[0]["start"]].rstrip()
    if any(comment[a["end"]:b["start"]].strip() for a, b in pairwise(parts)):
        return None
    # Не угадываем начало следующего абзаца, если подпись повреждена.
    tail = comment[parts[-1]["end"]:].strip()
    if tail:
        if _MARKER.search(tail) or _ACTION.search(tail):
            return None
        parts[-1]["comment"] = tail
    candidates = [
        {
            "text": p["body"], "comment": p["comment"], "uur": p["uur"], "udd": p["udd"],
            "page": pages[index] if pages else item["page"], "section_no": item["section_no"], "section": item["section"],
            "continues": None, "source_section": None,
        }
        for index, p in enumerate(parts)
    ]
    if len({_key(c["text"]) for c in candidates}) != len(candidates):
        return None
    return {"remaining": before, "items": candidates}


def _lines(value: str) -> str:
    # Совместимая нормализация всего Unicode могла бы превратить степень или дробь в обычные цифры.
    value = unicodedata.normalize("NFC", value).translate(_LIGATURES)
    value = re.sub(r"\u00ad[ \t]*\r?\n[ \t]*", "", value).replace("\u00ad", "")
    value = re.sub(r"(?<=[^\W\d_])-[ \t]*\r?\n[ \t]*(?=[^\W\d_])", "-", value)
    return "\n".join(" ".join(line.split()) for line in value.splitlines() if line.strip())


def _field(value: object) -> str:
    if not isinstance(value, str) or len(value) > 16000:
        return ""
    text = _lines(value).replace("\n", " ")
    return "" if any(unicodedata.category(c).startswith("C") for c in text) else text


def _key(text: str) -> str:
    # Ссылки, маркеры списков и различия в переносах не создают новую рекомендацию.
    text = re.sub(r"\[[\d ,;–—-]+\]", "", text)
    return re.sub(r"[\W_]+", "", text.casefold())


def _boundary(rest: str) -> bool:
    if not rest:
        return True
    if not rest.startswith("\n"):
        return False
    line = rest[1:].partition("\n")[0]
    return line.startswith(tuple(_BULLETS)) or bool(_TITLE.fullmatch(line))


def _page_bodies(layer: str, next_layer: str, page: int | None) -> tuple[str, str]:
    # Одиночное число может относиться к тексту. Проверяем нумерацию на обоих листах.
    current, following = layer.strip().splitlines(), next_layer.strip().splitlines()
    if page is not None and current and following:
        for edge in (0, -1):
            if current[edge].strip() == str(page) and following[edge].strip() == str(page + 1):
                current.pop(edge)
                following.pop(edge)
                break
    return "\n".join(current).strip(), "\n".join(following).strip()


def _blank(value: object) -> bool:
    return value is None or isinstance(value, str) and not value.strip()


def _neighbours(items: list, flat: str, start: int, end: int, page: int | None) -> tuple[str, str] | None:
    """Без заголовка нужны два однозначно найденных пункта по обе стороны на этом листе."""
    if page is None:
        return None
    left, right = {}, {}
    for item in items:
        if item.get("page") != page:
            continue
        text = _field(item.get("text")).lstrip(_BULLETS).strip()
        if len(text) < 30:
            continue
        offset = flat.find(text)
        if offset < 0 or flat.find(text, offset + 1) >= 0:
            continue
        pair = (_field(item.get("section_no")), _field(item.get("section")))
        if offset + len(text) <= start:
            left.setdefault(offset + len(text), set()).add(pair)
        elif offset >= end:
            right.setdefault(offset, set()).add(pair)
    if left and right:
        pairs = left[max(left)] | right[min(right)]
        if len(pairs) == 1:
            pair = pairs.pop()
            if all(pair):
                return pair
        # Противоречие на самом листе нельзя разрешить заголовком с предыдущей страницы.
        return "", ""
    return None


def _heading(layer: str, items: list) -> tuple[str, str, str] | None:
    """Вернуть номер, печатный и отображаемый заголовки. При неоднозначности остановить поиск."""
    lines = layer.splitlines()
    titles = [(i, match) for i, line in enumerate(lines) if (match := _TITLE.fullmatch(line))]
    if titles and re.search(r"(?:\.{3,}|…+)\s*\d+\s*$", layer, re.MULTILINE):
        # Строки оглавления с отточиями и номерами страниц не задают текущий раздел.
        return "", "", ""
    numbered_list = sum("." not in title["number"] for _, title in titles) > 1
    for i, match in reversed(titles):
        number, first = match.groups()
        printed = first
        # Продолжение должно начинаться со строчной буквы и не захватывать тело рекомендации.
        for line in lines[i + 1:i + 4]:
            if (
                not line[0].islower() or printed.endswith((".", "!", "?", ":", ";"))
                or _MARKER.search(line) or _ACTION.search(line) or "[" in line
            ):
                break
            printed += " " + line
        # Обычный нумерованный список нельзя принять за главы документа.
        entries = [item for item in items if item.get("section_no") == number]
        compact = printed.replace(" ", "")
        main_section = (
            not numbered_list and lines[i].startswith(number + ". ")
            and len(printed) > len(first) and not printed.endswith((".", ";", ":"))
        )
        if "." not in number and not main_section and not any(
            compact.startswith(_field(item.get("source_section") or item.get("section")).replace(" ", ""))
            for item in entries if item.get("section")
        ):
            if numbered_list:
                continue
            return "", "", ""
        corrected = {
            _field(item.get("section")) for item in entries
            if _field(item.get("source_section")).replace(" ", "") == compact
        }
        if len(corrected) > 1 or "" in corrected:
            return "", "", ""
        return number, printed, corrected.pop() if corrected else printed
    return None


def section_context(layers: list[str], snapshot: dict, page: int) -> dict:
    """Найти ближайший заголовок перед листом, не переходя через непрочитанные страницы."""
    for distance, layer in enumerate(reversed(layers[-8:]), 1):
        if page <= distance or not layer.strip():
            return {}
        heading = _heading(_lines(layer), snapshot["items"])
        if heading:
            number, _, section = heading
            return {"section_no": number, "section": section, "page": page - distance} if number else {}
    return {}


def _section(candidate, heading, neighbours, page, hint) -> dict:
    source_page = None
    if heading:
        number, printed, section = heading
    elif neighbours:
        number, section = neighbours
        printed = section
    elif hint and page and type(hint.get("page")) is int and max(1, page - 8) <= hint["page"] < page:
        source_page = hint["page"]
        number = _field(hint.get("section_no"))
        printed = section = _field(hint.get("section"))
    else:
        return {}
    if not number or not section:
        return {}
    if not _blank(candidate.get("section_no")) and _field(candidate["section_no"]) != number:
        return {}
    if not _blank(candidate.get("section")) and _field(candidate["section"]) not in (printed, section):
        return {}
    result = {"section_no": number, "section": section}
    if source_page:
        result["section_page"] = source_page
    return result


def _verify(
    candidate: dict, layer: str, flat: str, seam: int, page: int | None, items: list, section_hint: dict | None,
) -> dict | None:
    text = _field(candidate.get("text")).lstrip(_BULLETS).strip()
    if len(text) < 30 or len(text.split()) < 4 or not text[0].isupper() or not _ACTION.search(text):
        return None
    if _MARKER.search(text) or any(bullet in text for bullet in _BULLETS):
        return None
    start = flat.find(text)
    if start < 0 or start >= seam or flat.find(text, start + 1) >= 0:
        return None
    end = start + len(text)
    if end > seam:
        # Нельзя склеивать законченные пункты или захватить заголовок следующего раздела.
        continuation = layer[seam:].lstrip().partition("\n")[0]
        if layer[seam - 1] in ".!?]" or _TITLE.fullmatch(continuation):
            return None

    # Перенос сам по себе не начало пункта: иначе можно отбросить «не» или условие.
    before = layer[:start]
    if before.rsplit("\n", 1)[-1].strip() not in ("", *_BULLETS):
        return None
    previous = before.rstrip().rsplit("\n", 1)[-1]
    bullet = bool(previous) and previous in _BULLETS
    if bullet:
        previous = before.rstrip(" \n" + _BULLETS).rsplit("\n", 1)[-1]
    heading = _heading(before, items)
    title = _TITLE.fullmatch(previous)
    at_document_start = not previous and page in (None, 1)
    if not bullet and not title and not _LEVELS.fullmatch(previous) and not at_document_start:
        return None

    rest = layer[end:]
    if rest and not rest[0].isspace():
        return None
    levels = _LEVELS.match(rest.lstrip())
    if not levels and (not text.endswith((".", "!", "?", "]")) or not _boundary(rest)):
        return None

    neighbours = None if heading else _neighbours(items, flat[:seam], start, end, page)
    section = _section(candidate, heading, neighbours, page, section_hint)
    uur = udd = None
    comment = ""
    incomplete_comment = False
    if levels:
        letter = levels["uur"].upper().translate(_GRADE_LETTERS)
        if _blank(candidate.get("uur")) or _field(candidate["uur"]).upper().translate(_GRADE_LETTERS) == letter:
            uur = letter
        grade = int(levels["udd"])
        if _blank(candidate.get("udd")) or (type(candidate["udd"]) is int and candidate["udd"] == grade):
            udd = grade
        tail = rest.lstrip()[levels.end() :]
        end = len(layer) - len(tail)
        tail = tail.lstrip()
        label = _COMMENT.match(tail)
        if label:
            source = tail[label.end() :]
            end = len(layer) - len(source)
            source = source.lstrip()
            offset = len(layer) - len(source)
            lines = []
            # Граница листа сама по себе не подтверждает полноту комментария.
            for line in source.splitlines():
                if _boundary("\n" + line):
                    break
                if offset == seam + 1 and layer[seam - 1] in ".!?]" and _ACTION.match(line):
                    break
                lines.append(line)
                end = offset + len(line)
                offset = end + 1
            proposed = _field(candidate.get("comment"))
            if (
                proposed and proposed == " ".join(lines)
                and not _MARKER.search(proposed)
                and not any(b in proposed for b in _BULLETS)
                and (end < len(layer) or proposed.endswith((".", "!", "?", "]")))
            ):
                comment = proposed
            else:
                incomplete_comment = True
    point = {"text": text, "comment": comment, "section_no": None, "section": None, "uur": uur, "udd": udd, **section}
    if levels and levels["other"]:
        point["unusual_grade"] = True
    if end > seam:
        point["spans_pages"] = True
    if incomplete_comment:
        point["incomplete_comment"] = True
    return point


def _layers(layer: str, next_layer: str, page: int | None) -> tuple[str, str, int]:
    current, following = _page_bodies(layer, next_layer, page)
    # Обычный и мягкий дефисы на стыке обрабатываются так же, как при переносе строки.
    combined = _lines(current + "\n" + following)
    return combined, combined.replace("\n", " "), len(_lines(current))


def enrich_addition(
    candidate: dict, layer: str, snapshot: dict, *, page: int, next_layer: str = "", section_hint: dict | None = None,
) -> dict:
    """Дозаполнить старое предложение, сохранив цитату, комментарий и уже указанные поля."""
    result = candidate.copy()
    if not layer:
        return result
    verified = _verify(candidate, *_layers(layer, next_layer, page), page, snapshot["items"], section_hint)
    if verified:
        for field in ("section_no", "section", "uur", "udd"):
            if _blank(candidate.get(field)) and verified[field] is not None:
                result[field] = verified[field]
        if verified.get("unusual_grade"):
            result["unusual_grade"] = True
        if "section_page" in verified and _blank(candidate.get("section_page")):
            result["section_page"] = verified["section_page"]
    return result


def validate_additions(
    raw: list, layer: str, snapshot: dict, *, next_layer: str = "", page: int | None = None,
    section_hint: dict | None = None,
) -> tuple[list[dict], int]:
    """Вернуть дословно подтверждённые новые пункты и количество отклонённых предложений."""
    if not isinstance(raw, list):
        return [], 1
    if not raw or not layer:
        return [], len(raw)
    combined, flat, seam = _layers(layer, next_layer, page)
    known = {_key(_lines(item["text"])) for item in snapshot["items"]}
    accepted = []
    for candidate in raw[:_LIMIT]:
        if not isinstance(candidate, dict):
            continue
        point = _verify(candidate, combined, flat, seam, page, snapshot["items"], section_hint)
        if not point:
            continue
        key = _key(point["text"])
        if any(key in other or (len(other) >= 24 and other in key) for other in known):
            continue
        known.add(key)
        accepted.append(point)
    return accepted, len(raw) - len(accepted)
