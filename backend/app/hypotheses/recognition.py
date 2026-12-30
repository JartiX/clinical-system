"""Локализация возможных ошибок текстового слоя. Замены по словарю не выполняются."""

import re
from difflib import SequenceMatcher
from itertools import islice, pairwise

SUSPECT_WORD = re.compile(
    r"(?<=\w)[§¤](?=\w)|\b[а-яёА-ЯЁ]{2,}\d[а-яёА-ЯЁ]{2,}\b|\b[а-яё]+[А-ЯЁ]{2,}[а-яё]+\w*"
)
_MIXED = re.compile(
    rf"{SUSPECT_WORD.pattern}|(?<=[а-яёА-ЯЁ])\d(?=[а-яёА-ЯЁ])|(?<=[а-яё]{{2}})[А-ЯЁ]+(?=[а-яё])"
)
_PAREN_NUMBER = re.compile(r"((?:\b[а-яё]{3,} +){3})\(([0-9.,–— -]+)\)", re.IGNORECASE)


def different_numbers(text, comment):
    """Написания в одинаковом окружении различаются. По смыслу они могут быть верны оба."""
    for left in _PAREN_NUMBER.finditer(text):
        for right in _PAREN_NUMBER.finditer(comment):
            if left[1].casefold() == right[1].casefold() and left[2] != right[2]:
                yield left[0], right[0]


def focus_quotes(item):
    pairs = list(islice(different_numbers(item.text, item.comment), 12))
    for field, extra in (
        ("text", (left for left, _ in pairs)),
        ("comment", (right for _, right in pairs)),
        ("section", ()),
    ):
        for before in windows(getattr(item, field), extra):
            yield {"id": item.id, "field": field, "before": before}


def windows(text, extra=()):
    """Непересекающиеся дословные цитаты для прицельного сравнения со снимком."""
    hits = [m.span() for m in _MIXED.finditer(text)]
    for token in extra:
        start = text.find(token)
        if start >= 0 and text.rfind(token) == start:
            hits.append((start, start + len(token)))
    clusters = []
    for start, end in sorted(hits):
        if (
            clusters
            and start - clusters[-1][1] <= 65
            and end - clusters[-1][0] <= 145
            and ";" not in text[clusters[-1][1] : start]
        ):
            clusters[-1][1] = max(clusters[-1][1], end)
        else:
            clusters.append([start, end])
    for i, (start, end) in enumerate(clusters):
        left = (clusters[i - 1][1] + start) // 2 if i else 0
        right = (clusters[i + 1][0] + end) // 2 if i + 1 < len(clusters) else len(text)
        if i and (boundary := text.find(";", clusters[i - 1][1], start)) >= 0:
            left = boundary + 1
        if i + 1 < len(clusters) and (boundary := text.find(";", end, clusters[i + 1][0])) >= 0:
            right = boundary + 1
        margin = (236 - (end - start)) // 2
        if margin < 0:
            continue
        left, right = max(left, start - margin), min(right, end + margin)
        if left > 0 and text[left - 1].isalnum() and text[left].isalnum():
            space = text.find(" ", left, start)
            if space >= 0:
                left = space + 1
        if right < len(text) and text[right - 1].isalnum() and text[right].isalnum():
            space = text.rfind(" ", end, right)
            if space >= 0:
                right = space
        before = text[left:right].strip()
        if 20 <= len(before) <= 240 and text.find(before) == text.rfind(before):
            yield before


def corrected_issue(quote, rows, originals):
    """Не дублируем предупреждение, когда все отмеченные места покрыты отдельными правками."""
    if not SUSPECT_WORD.search(quote):
        return None
    fields = [
        (item["id"], field, item[field])
        for item in originals
        for field in ("text", "comment")
        if quote in (item.get(field) or "")
    ]
    if len(fields) != 1:
        return None
    key, field, source = fields[0]
    covered = set()
    for hit in SUSPECT_WORD.finditer(source):
        matching = [
            i
            for i, row in enumerate(rows)
            if row["kind"] == "edit"
            and row["id"] == key
            and row["field"] == field
            and row["start"] <= hit.start()
            and row["end"] >= hit.end()
            and source[row["start"] : row["end"]] == row["before"]
            and not SUSPECT_WORD.search(row["after"])
        ]
        if len(matching) != 1:
            return None
        covered.update(matching)
    return (key, sorted(covered)) if covered else None


def _damaged_notation(before, after):
    """Короткое латинское обозначение может не иметь ни одной общей буквы с OCR."""
    groups = r"\(([^()]*)\)"
    old, new = re.split(groups, before), re.split(groups, after)
    if not (len(old) == len(new) and len(old) in (3, 5) and old[::2] == new[::2]):
        return False
    if len(re.findall(r"\w", "".join(old[::2]))) < 8:
        return False
    damaged = False
    for raw, replacement in zip(old[1::2], new[1::2], strict=True):
        if raw == replacement:
            continue
        if not re.fullmatch(r"[a-zA-Zа-яёА-ЯЁ0-9 ,.-]{2,64}", raw):
            return False
        if not re.fullmatch(r"[A-Za-z][A-Za-z ,.-]*(?: \d+)?(?:, [А-ЯЁ]{2,6})?", replacement):
            return False
        if re.findall(r"\b\d+\b", raw) != re.findall(r"\d+", replacement):
            return False
        if re.findall(r"\b[А-ЯЁ]{2,6}\b", replacement) != re.findall(r"(?<=, )[А-ЯЁ]{2,6}\b", raw):
            return False
        if _MIXED.search(raw):
            damaged = True
        elif not re.fullmatch(r"[А-ЯЁ]{2,6}(?:, [А-ЯЁ]{2,6})?", raw):
            return False
    return damaged


def visual_change(before, after):
    """Сильно повреждённое обозначение можно только предложить эксперту по снимку."""
    if not (0 < len(before) <= 240 and 0 < len(after) <= 240 and len(after) <= len(before) + 32):
        return False
    if not SUSPECT_WORD.search(before) and _damaged_notation(before, after):
        return True
    if len(before) < 48:
        return False
    if not SUSPECT_WORD.search(before) or SUSPECT_WORD.search(after):
        return False
    if not (before[:7] == after[:7] and before[-7:] == after[-7:]):
        return False

    # Искажённое распознаванием обозначение в скобках, а не произвольный
    # пересказ. Не допускаем изменение самостоятельных числовых значений.
    def outside(value):
        body = re.sub(r"\([^()]*\)", "()", value)
        return re.sub(r"\b[А-ЯЁA-Z]\b", "_", body)

    return (
        "(" in before
        and ")" in before
        and "(" in after
        and ")" in after
        and outside(before) == outside(after)
        and re.findall(r"(?<![\w§¤])\d+(?![\w§¤])", before) == re.findall(r"(?<![\w§¤])\d+(?![\w§¤])", after)
        and re.search(r"[A-Za-z]{3,}", after)
        and SequenceMatcher(None, before, after, autojunk=False).ratio() >= 0.6
    )


def separate_context(candidates, source):
    """Убираем только общий неизменённый край двух разных цитат в повреждённом поле."""
    ordered = sorted(candidates, key=lambda a: a["start"])
    for first, second in pairwise(ordered):
        shared = first["end"] - second["start"]
        if not (0 < shared <= 32 and first["start"] < second["start"] and first["end"] < second["end"]):
            continue
        same = first["before"][-shared:]
        if same != first["after"][-shared:] or same != second["after"][:shared]:
            continue
        if not (first["before"][:-shared].strip() and first["after"][:-shared].strip()):
            continue
        left, right = first["before"][:-shared], second["before"][shared:]
        # Общий край иногда содержит единственное различие между двумя
        # однотипными обозначениями. Обе цитаты обязаны остаться уникальными.
        if source.find(left) == source.rfind(left):
            first.update(before=left, after=first["after"][:-shared], end=first["end"] - shared)
        elif right.strip() and second["after"][shared:].strip() and source.find(right) == source.rfind(right):
            second.update(before=right, after=second["after"][shared:], start=second["start"] + shared)
        else:
            continue
        first["visual"] = True
        second["visual"] = True


def independent_edits(edit, source):
    """Позволить принять исправление OCR отдельно от дальнейшей правки обычных слов."""
    before, after = edit["before"], edit["after"]
    if not _MIXED.search(before) or len(before) < 80:
        return [edit]
    tokens = r"\w+|[^\w\s]+|\s+"
    old, new = re.findall(tokens, before), re.findall(tokens, after)
    for i, j, length in SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks():
        if not i or i + length == len(old):
            continue
        shared = "".join(old[i : i + length])
        if len(shared) < 18 or " " not in shared:
            continue
        cut = shared.find(" ", len(shared) // 3)
        if cut < 0:
            continue
        a = len("".join(old[:i])) + cut
        b = len("".join(new[:j])) + cut
        if not _MIXED.search(before[:a]) or _MIXED.search(before[a:]):
            continue
        # Не выделяем отдельной правкой только пробел или изменение пунктуации.
        if re.findall(r"\w+", before[a:]) == re.findall(r"\w+", after[b:]):
            continue
        if any(
            len(part.strip()) < 16 or source.find(part) != source.rfind(part)
            for part in (before[:a], before[a:])
        ):
            continue
        return [
            {**edit, "before": before[:a], "after": after[:b], "end": edit["start"] + a, "visual": True},
            {**edit, "before": before[a:], "after": after[b:], "start": edit["start"] + a, "visual": True},
        ]
    return [edit]
