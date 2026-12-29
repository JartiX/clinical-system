"""Подтверждение новых пунктов по тексту страницы КР и её продолжения."""

import re
import unicodedata

_LIMIT = 8
_BULLETS = "•●▪"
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


def _verify(candidate: dict, layer: str, flat: str, seam: int, page: int | None) -> dict | None:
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

    number = section = uur = udd = None
    comment = ""
    incomplete_comment = False
    if title and (_field(candidate.get("section_no")), _field(candidate.get("section"))) == title.groups():
        number, section = title.groups()
    if levels:
        letter = levels["uur"].upper().translate(str.maketrans("АВС", "ABC"))
        if candidate.get("uur") == letter:
            uur = letter
        # В части PDF вместо «достоверности доказательств» напечатано «достоверности рекомендации».
        # Это граница пункта, но значение УДД в таком случае должен подтвердить эксперт.
        if not levels["other"] and type(candidate.get("udd")) is int and candidate["udd"] == int(levels["udd"]):
            udd = candidate["udd"]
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
    point = {"text": text, "comment": comment, "section_no": number, "section": section, "uur": uur, "udd": udd}
    if end > seam:
        point["spans_pages"] = True
    if incomplete_comment:
        point["incomplete_comment"] = True
    return point


def validate_additions(
    raw: list, layer: str, snapshot: dict, *, next_layer: str = "", page: int | None = None,
) -> tuple[list[dict], int]:
    """Вернуть дословно подтверждённые новые пункты и количество отклонённых предложений."""
    if not isinstance(raw, list):
        return [], 1
    if not raw or not layer:
        return [], len(raw)
    current, following = _page_bodies(layer, next_layer, page)
    seam = len(_lines(current))
    # Обычный и мягкий дефисы на стыке обрабатываются так же, как при переносе строки.
    combined = _lines(current + "\n" + following)
    flat = combined.replace("\n", " ")
    known = {_key(_lines(item["text"])) for item in snapshot["items"]}
    accepted = []
    for candidate in raw[:_LIMIT]:
        if not isinstance(candidate, dict):
            continue
        point = _verify(candidate, combined, flat, seam, page)
        if not point:
            continue
        key = _key(point["text"])
        if any(key in other or (len(other) >= 24 and other in key) for other in known):
            continue
        known.add(key)
        accepted.append(point)
    return accepted, len(raw) - len(accepted)
