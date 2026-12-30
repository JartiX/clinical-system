"""Перекрывающиеся отрывки с абсолютными позициями в неизменной версии документа."""

import re
from dataclasses import dataclass

SIZE = 5000
OVERLAP = 900
_BREAKS = (re.compile(r"\n+"), re.compile(r"[.!?;]\s+"), re.compile(r"\s+"))


@dataclass(frozen=True)
class Window:
    start: int
    cursor: int
    end: int
    selection: tuple[int, int] | None = None

    def contains(self, start: int, end: int) -> bool:
        # Вторая копия старой цитаты — только контекст. Пересечение границы принадлежит
        # следующему запросу, в котором видны и начало, и окончание утверждения.
        return self.start <= start < end <= self.end and end > self.cursor


def _edge(text: str, left: int, right: int, *, last: bool) -> int:
    for splitter in _BREAKS:
        matches = list(splitter.finditer(text, left, right))
        if matches:
            return matches[-1 if last else 0].end()
    return right if last else left


def windows(text: str, cursor: int = 0):
    """Сначала ищем границу абзаца, затем предложения и слова. Гарантируем продвижение."""
    while cursor < len(text):
        start = (
            _edge(text, max(0, cursor - OVERLAP - 300), cursor - OVERLAP, last=False)
            if cursor > OVERLAP
            else 0
        )
        limit = start + SIZE
        end = len(text) if limit >= len(text) else _edge(text, limit - 800, limit, last=True)
        yield Window(start, cursor, end)
        cursor = end


def subdivide(text: str, window: Window) -> tuple[Window, Window] | None:
    """При обрыве ответа сократить только неразобранную часть, оставив контекст на стыке."""
    size = window.end - window.cursor
    if window.selection or size < 640:
        return None
    middle = window.cursor + size // 2
    pivot = _edge(text, middle - size // 10, middle + size // 10, last=True)
    if not window.cursor < pivot < window.end:
        return None
    overlap = min(OVERLAP, size // 5)
    start = _edge(text, max(window.start, pivot - overlap - 120), pivot - overlap, last=False)
    # При повторном делении большого окна уже обработанный контекст может
    # превышать объём нового текста. Сохраняем ближайшие фразы с обеих сторон.
    left = max(window.start, _edge(
        text, max(0, window.cursor - overlap - 120), max(0, window.cursor - overlap), last=False
    ))
    return Window(left, window.cursor, pivot), Window(start, pivot, window.end)
