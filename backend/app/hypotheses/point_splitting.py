"""Разделение рекомендаций, попавших в комментарий, с сохранением цитат и оценок."""

import re
from itertools import pairwise

_GRADE_LETTERS = str.maketrans("АВС", "ABC")
_LEVELS = re.compile(
    r"(?:УУР|Уровень\s+убедительности\s+рекомендаци[ий])\s*[:–—−-]?\s*(?P<uur>[ABCАВС])"
    r"\s*(?P<paren>\()?\s*[,;]?\s*(?:УДД|уровень\s+достоверности\s+(?:доказательств|(?P<other>рекомендации)))"
    r"\s*[:–—−-]?\s*(?P<udd>[1-5])\b(?![.,]\d)(?(paren)\s*\))[.;]?",
    re.IGNORECASE,
)
_COMMENT = re.compile(r"Комментар(?:ий|ии)\b[ :–—-]*", re.IGNORECASE)
_MARKER = re.compile(
    r"\b(?:УУР|УДД|Уровень\s+(?:убедительности|достоверности)|Комментар(?:ий|ии))\b", re.IGNORECASE
)
_ACTION = re.compile(r"\bрекоменд(?:у(?:ется|ются)|ован[оыа]?)\b", re.IGNORECASE)
_EMPTY_GRADE = re.compile(
    r"Уровень\s+убедительности\s+рекомендаци[ий]\s*[:–—−-]?\s*([ABCАВС])\s*\("
    r"уровень\s+достоверности\s+(?:доказательств|рекомендации)\s*[:–—−-]?\s*\)?[.;]?\s*$",
    re.IGNORECASE,
)


def _key(text: str) -> str:
    # Ссылки, маркеры списков и различия в переносах не создают новую рекомендацию.
    text = re.sub(r"\[[\d ,;–—-]+\]", "", text)
    return re.sub(r"[\W_]+", "", text.casefold())


def embedded_points(comment: str) -> list[dict]:
    """Проверяем полные подписи уровней внутри комментария, не переписывая оригинал."""
    parts = []
    previous = 0
    for level in _LEVELS.finditer(comment):
        body = comment[previous : level.start()].rstrip()
        # Уровень в скобках внутри предложения может пояснять ссылку на исследование.
        if not body.endswith((".", "!", "?", "]")):
            previous = level.end()
            continue
        actions = list(_ACTION.finditer(body))
        if actions:
            boundaries = list(
                re.finditer(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])|[•●▪]\s*", body[: actions[-1].start()])
            )
            offset = boundaries[-1].end() if boundaries else 0
            start = previous + offset + len(body[offset:]) - len(body[offset:].lstrip())
            end = level.end()
            tail = comment[end:].lstrip()
            # Комментарий после подписи принадлежит этому пункту. Неполную
            # следующую подпись никогда не переносим вместе с ним.
            if (marker := _COMMENT.match(tail)) and not _MARKER.search(tail, marker.end()):
                end = len(comment)
            if start < level.start() and not _COMMENT.match(comment, start):
                # Промежуточный комментарий относится к предыдущей паре оценок.
                # Независимые действия и неясные разрывы оставляем на ручную сверку.
                if parts:
                    prior = parts[-1]
                    gap = comment[prior["end"] : start].strip()
                    if (
                        (label := _COMMENT.match(gap))
                        and not _MARKER.search(gap, label.end())
                        and not _ACTION.search(gap)
                    ):
                        prior["comment"] = gap
                        prior["end"] = start
                        prior["text"] = comment[prior["start"] : start]
                parts.append(
                    {
                        "start": start,
                        "end": end,
                        "text": comment[start:end],
                        "body": comment[start : level.start()].strip(),
                        "comment": comment[level.end() : end].strip(),
                        "uur": level["uur"].upper().translate(_GRADE_LETTERS),
                        "udd": int(level["udd"]),
                    }
                )
        previous = level.end()
    missing = _EMPTY_GRADE.search(comment, previous)
    if missing:
        body = comment[previous : missing.start()].rstrip()
        action = list(_ACTION.finditer(body))
        if action and body.endswith((".", "]")):
            boundaries = list(
                re.finditer(r"(?<=[.!?»])\s+(?=[А-ЯЁA-Z])|[•●▪]\s*", body[: action[-1].start()])
            )
            offset = boundaries[-1].end() if boundaries else 0
            start = previous + offset + len(body[offset:]) - len(body[offset:].lstrip())
            if not _COMMENT.match(comment, start):
                if parts:
                    prior = parts[-1]
                    prior["comment"] = comment[prior["end"] : start].strip()
                    prior["end"] = start
                    prior["text"] = comment[prior["start"] : start]
                parts.append(
                    {
                        "start": start,
                        "end": len(comment),
                        "text": comment[start:],
                        "body": comment[start : missing.start()].strip(),
                        "comment": "",
                        "uur": missing[1].upper().translate(_GRADE_LETTERS),
                        "udd": "not_stated",
                    }
                )
    return parts


def split_comment(item: dict, pages: list[int] | None = None) -> dict | None:
    """Вернуть готовую разметку либо оставить неясную границу на сверку."""
    comment = item["comment"]
    parts = embedded_points(comment)
    if not parts or item.get("continues"):
        return None
    if pages and len(pages) != len(parts):
        return None
    before = comment[: parts[0]["start"]].rstrip()
    if any(comment[a["end"] : b["start"]].strip() for a, b in pairwise(parts)):
        return None
    # Не угадываем начало следующего абзаца, если подпись повреждена.
    tail = comment[parts[-1]["end"] :].strip()
    if tail:
        if _MARKER.search(tail) or _ACTION.search(tail):
            return None
        parts[-1]["comment"] = tail
    candidates = [
        {
            "text": p["body"],
            "comment": p["comment"],
            "uur": p["uur"],
            "udd": p["udd"],
            "page": pages[index] if pages else item["page"],
            "section_no": item["section_no"],
            "section": item["section"],
            "continues": None,
            "source_section": None,
        }
        for index, p in enumerate(parts)
    ]
    if len({_key(c["text"]) for c in candidates}) != len(candidates):
        return None
    return {"remaining": before, "items": candidates}
