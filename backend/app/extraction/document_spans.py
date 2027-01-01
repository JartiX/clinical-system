"""Строки документа и границы фраз со смещениями в неизменённом тексте."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from .language import CLINICAL_TYPES, boundaries, language
from .measurement_values import _continued_unit
from .negation import _continued_denial
from .regimen_lines import (
    _continues_regimen_list,
    _wrapped_dose_step,
    _wrapped_regimen,
)
from .study_context import StudyScope, study_lines, study_scopes
from .term_matching import _administrative_heading, _fold


@dataclass(frozen=True)
class Clause:
    text: str
    start: int
    cursor: int
    separator: str | None


@dataclass(frozen=True)
class DocumentLine:
    text: str
    start: int
    end: int
    scope: StudyScope | None
    lines: list[str]
    index: int
    can_continue: bool

    @property
    def following(self) -> str:
        return self.lines[self.index + 1] if self.index + 1 < len(self.lines) else ""

    def next_rows(self, count: int) -> list[str]:
        return self.lines[self.index + 1:self.index + 1 + count]

    def clauses(self, text: str, line: str, line_offset: int) -> Iterator[Clause]:
        """Продолжение, перешедшее к текущей цитате, пропускаем в начале следующей строки."""
        cursor = 0
        for delimiter in [*boundaries(line), None]:
            if delimiter and delimiter.start() < cursor:
                continue
            ellipsis = (
                re.match(r"\.{3,}", line[delimiter.start():])
                if delimiter and delimiter[0] == "." and re.search(r"\d\s*$", line[cursor:delimiter.start()])
                else None
            )
            if (
                delimiter and delimiter[0] == ";"
                and _continues_regimen_list(line[cursor:delimiter.start()], line[delimiter.end():])
            ):
                continue
            if (
                delimiter
                and delimiter[0].startswith(",")
                and re.match(r"(?:через|спустя|затем|потом)\b", line[delimiter.end() :])
                and (
                    language()["uncertainty"].search(line[cursor : delimiter.start()])
                    or _wrapped_dose_step(line[cursor:delimiter.start()], line[delimiter.end():])
                )
            ):
                continue
            limit = (
                delimiter.start() + ellipsis.end()
                if ellipsis
                else delimiter.end()
                if delimiter
                and (delimiter[0] in {"?", "!"} or line.endswith(("рт. ст.", "рт.ст."), 0, delimiter.end()))
                else delimiter.start()
                if delimiter
                else len(line)
            )
            raw_clause = line[cursor:limit]
            clause = raw_clause.strip()
            start = line_offset + cursor + len(raw_clause) - len(raw_clause.lstrip())
            if (
                delimiter is None and self.can_continue
                and (extra := _continued_denial(clause, self.following)
                     or _continued_unit(clause, self.following))
            ):
                clause = _fold(text[start : self.end + extra])
                # Сохраняем исходные координаты остатка строки после переноса.
                following = self.following
                if following[extra:].startswith(","):
                    extra += 1
                self.lines[self.index + 1] = " " * extra + following[extra:]
            yield Clause(clause, start, cursor, delimiter[0] if delimiter else None)
            cursor = limit if ellipsis else delimiter.end() if delimiter else len(line)


def document_lines(text: str, doc_type: str) -> Iterator[DocumentLine]:
    """Соединить разорванные назначения и заголовки только в пределах одной области."""
    offset = 0
    lines = study_lines(_fold(text))
    scopes = study_scopes(lines)
    for line_index, source_line in enumerate(lines):
        if not source_line:
            continue
        scope = scopes.get(line_index)
        if not scope and (doc_type in CLINICAL_TYPES or doc_type == "informant_record"):
            for following_index in range(line_index + 1, len(lines)):
                following = lines[following_index]
                if (
                    not source_line.endswith(("\n", "\r")) or following_index in scopes
                    or not (
                        _wrapped_regimen(source_line.rstrip(), following.strip())
                        or (field := re.match(r"^\s*[а-я]+\b", following)) and
                        _administrative_heading(source_line.rstrip(), following[field.end():])
                    )
                ):
                    break
                # Пробелы той же длины сохраняют смещения в исходном документе.
                source_line = source_line.replace("\r", " ").replace("\n", " ") + following
                lines[following_index] = ""
        skip = scope.skip if scope else 0
        usable = source_line[skip:]
        line = usable.strip()
        line_offset = offset + skip + len(usable) - len(usable.lstrip())
        offset += len(source_line)
        can_continue = (
            line_index + 1 < len(lines) and source_line.endswith(("\r", "\n")) and line_index + 1 not in scopes
        )
        yield DocumentLine(line, line_offset, offset, scope, lines, line_index, can_continue)
