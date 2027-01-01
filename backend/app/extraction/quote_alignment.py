"""Дословные привязки и проверка видимости цитат в пределах разрешённой части документа."""

import re
from dataclasses import dataclass

from ..morphology import analyzer
from .windows import SIZE, Window

_STATEMENT_END = re.compile(r"[.!?;]+(?=\s|$)|\n+")
_WRAP = r"(?<=[\w,–—\-)])[ \t]*\r?\n[ \t]*"
_SOFT_BREAK = re.compile(_WRAP + "(?=[а-яёa-z])")



def continues_line(text: str, end: int) -> bool:
    if _SOFT_BREAK.match(text, end):
        return True
    gap = re.compile(r"[ \t]*\r?\n[ \t]*").match(text, end)
    if not gap:
        return False
    line = next(statements(text[gap.end():]), None)
    return bool(line and not line[0] and _observation_join(text[:end].rsplit("\n", 1)[-1], gap[0], line[1]))


def statements(text: str):
    """Дать модели короткие ссылки, различающие одинаковые фразы на разных позициях."""
    left = 0
    for boundary in _STATEMENT_END.finditer(text):
        body = text[left:boundary.end()]
        if body.strip():
            yield left + len(body) - len(body.lstrip()), body.strip()
        left = boundary.end()
    body = text[left:]
    if body.strip():
        yield left + len(body) - len(body.lstrip()), body.strip()


def _observation_join(first: str, gap: str, second: str) -> bool:
    """Соседние номера строк сами по себе не доказывают продолжение результата."""
    if ":" in second or "№" in second or gap.count("\n") > 1 or not gap.isspace():
        return False
    if first.endswith("."):
        # Сокращение внутри синтаксической группы, а не конец самостоятельной фразы.
        short = re.search(r"\b([а-яё]{1,5})\.$", first.lower())
        if not short or not second[0].islower():
            return False
        form = analyzer().parse(short[1])[0]
        return "Abbr" in form.tag or (not form.is_known and short[1][-1] not in "аеёиоуыэюя")
    if "\n" not in gap or not re.search(r"[\w,–—\-)]$", first):
        return False
    if second[0].islower():
        return True
    negated = re.match(r"не\s+([а-яё]+)\b", second.lower())
    if negated and analyzer().parse(negated[1])[0].tag.POS == "PRTS":
        return True
    # Последнее слово составного названия может быть написано с прописной.
    # Не продолжаем результат на самостоятельное предложение или заголовок.
    tail = re.fullmatch(r"([А-ЯЁ][а-яё]{2,})[.;]", second)
    words = re.findall(r"\b[а-яё]+\b", first.lower())
    if not tail or len(words) < 2:
        return False
    forms = analyzer().parse(tail[1])
    if any("Surn" in f.tag or "Patr" in f.tag or (f.is_known and "Name" in f.tag) for f in forms):
        return False
    if not any(f.tag.case == "gent" or not f.is_known for f in forms):
        return False
    return all(any(f.tag.case == "gent" for f in analyzer().parse(word)) for word in words[-2:])


def _result_start(text: str, begin: int, offset: int, value: str) -> int:
    """Не присоединять к результату номер и дату бланка, не удалять владельца."""
    split = re.search(r"\)\s*[:–—-]\s*(?=[А-ЯЁ])", value)
    if not split:
        return offset
    line = text.rfind("\n", begin, offset) + 1
    header = text[max(begin, line):offset + split.start()]
    # Только однозначные реквизиты без отдельной реплики, глагола и имени.
    if not re.fullmatch(r"\s*(?:[А-ЯЁа-яё][а-яё]+\s+№\s*■+|[А-ЯЁ]{2,8})\s*\(\s*■+[г. \t]*", header):
        return offset
    return offset + split.end()


def _unique(text: str, phrase: str) -> tuple[int, int]:
    if not isinstance(phrase, str) or not phrase.strip() or len(phrase) > SIZE:
        raise ValueError()
    first = text.find(phrase)
    if first >= 0:
        if first != text.rfind(phrase):
            raise ValueError()
        return first, first + len(phrase)
    # Представление пробелов при распознавании может отличаться. Внутренние
    # пробелы восстанавливаем из оригинала. Переход на другую строку значим.
    if "\n" in phrase or "\r" in phrase or not re.search(r"[^\S\r\n]", phrase):
        raise ValueError()
    parts = re.split(r"[^\S\r\n]+", phrase.strip())
    pattern = re.compile(r"[^\S\r\n]+".join(map(re.escape, parts)))
    match = pattern.search(text)
    if not match or pattern.search(text, match.start() + 1):
        raise ValueError()
    return match.span()


def _whole_words(text, start, end):
    return not (
        (start and text[start - 1].isalnum() and text[start].isalnum())
        or (end < len(text) and text[end - 1].isalnum() and text[end].isalnum())
    )


@dataclass(frozen=True)
class EvidenceWindow:
    text: str
    window: Window
    blocked: list | tuple
    ambiguous: list | tuple

    def visible(self, start: int, end: int) -> bool:
        return (
            self.window.start <= start < end <= self.window.end
            and "■" not in self.text[start:end]
            and not any(a < end and b > start for a, b in self.blocked)
        )

    def disputed(self, start: int, end: int) -> bool:
        return any(a < end and b > start for a, b in self.ambiguous)

    def locate(self, phrase: str, anchor: str | None = None) -> tuple[int, int]:
        """Проверить уникальность в документе, включая повторы вне текущего окна."""
        if anchor is None:
            start, end = _unique(self.text, phrase)
        else:
            if not isinstance(anchor, str) or len(anchor) <= len(phrase):
                raise ValueError()
            first, last = _unique(self.text, anchor)
            if not self.visible(first, last) or not _whole_words(self.text, first, last):
                raise ValueError()
            left, right = _unique(self.text[first:last], phrase)
            start, end = first + left, first + right
        if not self.visible(start, end) or not _whole_words(self.text, start, end):
            raise ValueError()
        return start, end

    def statement(self, start, end):
        """Включить оставшиеся слова фразы, не заглядывая за разрешённые границы."""
        left = max(self.text.rfind(c, 0, start) for c in "\n.!?;") + 1
        right = re.search(r"[.!?;](?!\d)|\r?\n", self.text[end:])
        if self.text[end - 1] not in ".!?;":
            end = end + right.start() if right else len(self.text)
        while left < start and self.text[left].isspace():
            left += 1
        if not self.visible(left, end):
            raise ValueError()
        return left, end

    def paragraph(self, start: int, end: int) -> tuple[int, int]:
        """Продолжать результат только по смежным строкам внутри проверенного окна."""
        if not self.visible(start, end):
            raise ValueError()
        text = self.text
        begin, limit = self.window.start, self.window.end
        rows = [(begin + offset, value) for offset, value in statements(text[begin:limit])]
        first = next((i for i, (left, row) in enumerate(rows) if left <= start < left + len(row)), None)
        if first is None:
            raise ValueError()

        def linked(i):
            left, value = rows[i]
            offset, following = rows[i + 1]
            return _observation_join(value, text[left + len(value):offset], following)

        initial = rows[first][0]
        last = first
        while last + 1 < len(rows) and linked(last):
            last += 1
        if end > rows[last][0] + len(rows[last][1]):
            raise ValueError()
        while first and linked(first - 1):
            first -= 1
        left = _result_start(text, begin, *rows[first])
        right = rows[last][0] + len(rows[last][1])
        if first == 0 and begin and left == rows[0][0]:
            raise ValueError()
        if last == len(rows) - 1 and limit < len(text) and text[right-1] not in ".;?!":
            raise ValueError()
        # У точной цитаты может отсутствовать заключительный знак. Вопрос
        # всё равно отклоняем, даже если его знак остался за пределами цитаты.
        if end == right - 1 and text[end] in ".;!":
            right = end
        if start < left or end > right or not self.visible(left, right) or right - left > 250:
            raise ValueError()
        # Не принимаем обрезанное цитирование отдельной строки. Начать с её
        # продолжения можно только когда начало восстановлено целиком.
        if start not in (initial, left):
            raise ValueError()
        if end != right and not any(
            not text[end:a + len(v)].strip(" .;") for a, v in rows[first:last + 1] if a < end <= a + len(v)
        ):
            raise ValueError()
        return left, right
