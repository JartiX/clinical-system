"""Чтение выгрузок анкет с разделителями CSV, Excel и табуляцией."""

import csv
import io
from collections.abc import Iterable


class DelimiterError(ValueError):
    """Безопасная диагностика без текста полей."""


def _consistent(text: str, delimiter: str) -> bool:
    """Запятая может быть частью вопроса в выгрузке с точкой с запятой."""
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        width = len(next(reader))
        if width < 2:
            return False
        rows = 0
        for row in reader:
            if not row:
                continue
            if len(row) < width or any(v.strip() for v in row[width:]):
                return False
            rows += 1
            if rows == 10:
                break
        return bool(rows)
    except (csv.Error, StopIteration):
        return False


def read_rows(text: str) -> Iterable[list[str]]:
    # Первая логическая запись может содержать запятые, удвоенные кавычки
    # и переносы строк внутри подписей. Двойная кавычка дважды меняет состояние.
    text = text.removeprefix("\ufeff")
    quoted = False
    delimiters = set()
    for char in text:
        if char == '"':
            quoted = not quoted
        elif not quoted:
            if char in "\r\n":
                break
            if char in ",;\t":
                delimiters.add(char)
    if len(delimiters) > 1:
        delimiters = {candidate for candidate in delimiters if _consistent(text, candidate)}
        if len(delimiters) != 1:
            raise DelimiterError("Неоднозначный разделитель CSV. Заключите заголовки с разделителями в кавычки")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=next(iter(delimiters), ","), strict=True)
    try:
        yield from reader
    except csv.Error:
        raise DelimiterError(f"Проверьте структуру CSV около строки {reader.line_num}") from None
