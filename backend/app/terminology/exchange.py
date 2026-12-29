"""Чтение пользовательских таблиц, экспорт и проверка изменений без записи в БД."""

import csv
import hashlib
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, replace

from fastapi import HTTPException
from pydantic import ValidationError

from ..extraction.catalog import catalog_terms, term_key
from ..extraction.measurements import normalized_unit
from ..extraction.term_text import term_name
from ..models import TerminologyProposal
from .service import Availability, Proposal, _code, _unit, check_overlaps, reserved_code

LIMIT = 2 * 1024 * 1024
MAX_ROWS = 2000
COLUMNS = ("fact_type", "label", "code", "unit", "alias")
HEADERS = dict(zip(("тип", "название", "код", "единица", "синоним"), COLUMNS, strict=True))
TYPES = {
    "диагноз": "diagnosis",
    "симптом": "symptom",
    "событие": "event",
    "измерение": "measurement",
    "препарат": "medication",
}


def digest(data) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def export_csv(catalog=()) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for term in sorted(catalog, key=lambda t: (t.fact_type, term_key(t.label), t.code or "")):
        for alias in (None, *term.aliases):
            row = [term.fact_type, term.label, term.code, term.unit, alias]
            # В старых словарях могли быть допустимы ведущие знаки формул электронных таблиц.
            writer.writerow(
                ["'" + s if s and s.lstrip().startswith(("=", "+", "-", "@")) else s for s in row]
            )
    return output.getvalue().encode("utf-8-sig")


def export_parts(catalog) -> bytes:
    """Разбить снимок на CSV, сохраняя синонимы рядом с понятием."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        group = []
        size = 0
        part = 1
        for term in sorted(catalog, key=lambda t: (t.fact_type, term_key(t.label), t.code or "")):
            # Для очень большого набора синонимов повторяем понятие в начале каждой части.
            for index in range(0, max(1, len(term.aliases)), MAX_ROWS - 1):
                aliases = term.aliases[index : index + MAX_ROWS - 1]
                if size + 1 + len(aliases) > MAX_ROWS:
                    archive.writestr(f"terminology-{part:04d}.csv", export_csv(group))
                    group = []
                    size = 0
                    part += 1
                group.append(replace(term, aliases=aliases))
                size += 1 + len(aliases)
        if group:
            archive.writestr(f"terminology-{part:04d}.csv", export_csv(group))
    return output.getvalue()


def _decode(raw: bytes) -> str:
    if len(raw) > LIMIT:
        raise HTTPException(413, "Файл больше 2 МиБ. Разделите его на несколько частей.")
    if not raw or b"\0" in raw:
        raise HTTPException(422, "Нужен непустой текстовый CSV в UTF-8 или Windows-1251.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            if raw.startswith(b"\xef\xbb\xbf"):
                raise HTTPException(422, "В файле с меткой UTF-8 повреждены символы.")
            return raw.decode("cp1251")
        except UnicodeDecodeError as exc:
            raise HTTPException(422, "Сохраните таблицу в UTF-8 и повторите проверку.") from exc


def _header(text: str):
    for delimiter in (";", ",", "\t"):
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        try:
            row = next(reader, None)
        except csv.Error:
            continue
        if not row:
            continue
        names = [HEADERS.get(key, key) for key in map(term_key, row)]
        if len(set(names)) == len(names) and {"fact_type", "label"} <= set(names) <= set(COLUMNS):
            return reader, names
    raise HTTPException(
        422,
        "Проверьте заголовок. Нужны fact_type и label, допустимы code, unit, alias. Используйте шаблон без лишних и повторяющихся столбцов.",
    )


@dataclass
class Line:
    line: int
    values: dict
    status: str = "new"
    message: str = ""
    entry: TerminologyProposal | None = None

    def mark(self, status, message):
        self.status, self.message = status, message
        self.entry = None

    def view(self):
        values = self.values.copy()
        if self.status == "invalid":
            # Не отражаем свободный текст, ошибочно попавший в таблицу.
            if values["fact_type"] not in TYPES.values():
                values["fact_type"] = ""
            for key in ("label", "alias"):
                try:
                    if values[key]:
                        term_name(values[key])
                except ValueError:
                    values[key] = ""
            for key, validator in (("unit", _unit), ("code", _code)):
                try:
                    validator(values["fact_type"], values[key])
                except HTTPException:
                    values[key] = None
        return {**values, "line": self.line, "status": self.status, "message": self.message}


def parse(raw: bytes, edits: str) -> tuple[list[Line], str]:
    try:
        changes = json.loads(edits)
        json.dumps(changes, ensure_ascii=False).encode("utf-8")
        if not isinstance(changes, dict) or len(changes) > MAX_ROWS:
            raise ValueError()
        for key, value in changes.items():
            if (
                not key.isdecimal()
                or value is not None
                and (
                    not isinstance(value, dict)
                    or set(value) != set(COLUMNS)
                    or any(cell is not None and not isinstance(cell, str) for cell in value.values())
                )
            ):
                raise ValueError()
    except (ValueError, TypeError, RecursionError) as exc:
        raise HTTPException(422, "Некорректный список правок. Загрузите файл заново.") from exc
    fingerprint = digest([hashlib.sha256(raw).hexdigest(), changes])
    reader, columns = _header(_decode(raw))
    result = []
    try:
        while True:
            number = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            if not row:
                continue
            if len(result) >= MAX_ROWS:
                raise HTTPException(
                    422,
                    "В одной партии может быть до 2 000 строк. Для переноса большого словаря выгрузите его по частям.",
                )
            edited = str(number) in changes
            values = changes.pop(str(number), dict(zip(columns, row, strict=False)))
            line = Line(number, {key: "" for key in COLUMNS})
            result.append(line)
            if values is None:
                line.mark("excluded", "Исключено до загрузки")
                continue
            cleaned = {key: (values.get(key) or "").strip() for key in COLUMNS}
            kind = term_key(cleaned["fact_type"])
            cleaned["fact_type"] = TYPES.get(kind, kind)
            for key in ("unit", "code", "alias"):
                cleaned[key] = cleaned[key] or None
            line.values = cleaned
            if not edited and len(row) != len(columns):
                line.mark("invalid", f"Ожидалось столбцов — {len(columns)}, получено — {len(row)}.")
                continue
            try:
                Proposal.model_validate(cleaned)
                for key in ("label", "alias"):
                    if cleaned[key]:
                        cleaned[key] = term_name(cleaned[key])
                if any(c and (not c.isprintable() or c[0] in "=+-@") for c in cleaned.values()):
                    raise ValueError("Уберите формулы и управляющие символы.")
            except ValidationError:
                line.mark("invalid", "Проверьте тип, название и длину полей.")
            except ValueError as exc:
                line.mark("invalid", str(exc))
    except csv.Error as exc:
        raise HTTPException(
            422, f"Не удалось прочитать строку {reader.line_num}. Проверьте кавычки и длину полей."
        ) from exc
    if changes or not result:
        raise HTTPException(422, "В файле нет строк с данными или номера исправленных строк не совпадают.")
    return result, fingerprint


def _equal_unit(left, right):
    return normalized_unit(left or "") == normalized_unit(right or "")


def _pair(kind, label):
    return kind, term_key(label)


def _same(item, other):
    return (
        _pair(item.fact_type, item.label) == _pair(other.fact_type, other.label)
        and term_key(item.alias or "") == term_key(other.alias or "")
        and (not item.code or term_key(item.code) == term_key(other.code or ""))
        and (not item.unit or _equal_unit(item.unit, other.unit))
    )


class Planner:
    """Сначала сверяем понятия, затем синонимы, в том числе стоящие выше цели."""

    def __init__(self, rows, edits=()):
        self.catalog = catalog_terms(rows, edits)
        self.active = {_pair(t.fact_type, t.label): t for t in self.catalog}
        self.base_codes = {}
        for term in self.catalog:
            if term.original_label is not None:
                self.active.setdefault(_pair(term.fact_type, term.original_label), term)
                self.base_codes[_pair(term.fact_type, term.code)] = term
        self.targets = {
            _pair(r.fact_type, r.label): r.id for r in rows if r.status == "approved" and not r.alias
        }
        self.pending_targets = {
            _pair(r.fact_type, r.label): r for r in rows if r.status == "pending" and not r.alias
        }
        self.pending = {term_key(r.alias or r.label): r for r in rows if r.status == "pending"}
        self.check = Availability(rows, self.catalog)
        self.names = {}
        self.codes = {}
        self.concepts = {}

    def prepare(self, lines):
        for alias in (False, True):
            for line in lines:
                if line.status != "new" or bool(line.values["alias"]) != alias:
                    continue
                try:
                    self._check(line)
                except HTTPException as exc:
                    line.mark("invalid" if exc.status_code == 422 else "conflict", exc.detail)
        # Действующие записи каждого типа должны распознаваться и после публикации всей партии.
        by_line = {line.line: line for line in lines}
        for entry, inner in check_overlaps(
            {phrase: line.entry for phrase, line in self.names.items() if line.entry}
        ):
            by_line[entry.line].mark("conflict", f"Фраза перекрывает другой тип в строке {inner.line}.")
        # Не оставляем синонимы от спорных строк с одинаковым названием.
        for line in lines:
            if line.entry and line.entry.alias:
                parent = self.concepts.get(_pair(line.entry.fact_type, line.entry.label))
                if parent and not parent.entry:
                    line.mark("conflict", "Сначала устраните конфликт у исходного понятия.")

    def _check(self, line):
        v = line.values
        item = TerminologyProposal(id=uuid.uuid4(), line=line.line, **v)
        key = _pair(item.fact_type, item.label)
        phrase = term_key(item.alias or item.label)
        if item.fact_type == "diagnosis" and item.code:
            item.code = _code(item.fact_type, item.code)
        target = self.active.get(key)
        base = self.base_codes.get(_pair(item.fact_type, item.code)) if item.code else None
        if base is not None and base is not target:
            line.mark(
                "conflict",
                f"Код {base.code} закреплён за исходным понятием «{base.label}». "
                "Укажите его действующее или исходное название. "
                "Чтобы применить формулировку из файла, эксперт должен сначала утвердить её в словаре.",
            )
            return
        if target:
            if item.code and term_key(item.code) != term_key(target.code or ""):
                line.mark("conflict", "У понятия в словаре другой код.")
                return
            if item.unit and not _equal_unit(item.unit, target.unit):
                line.mark("conflict", "У понятия в словаре другая единица.")
                return
            if not item.alias or any(term_key(a) == phrase for a in target.aliases):
                line.mark("duplicate", "Уже в действующем словаре")
                return
            item.target_id = self.targets.get(key)
            item.code, item.unit, item.label = target.code, target.unit, target.label
        elif item.alias:
            parent = self.concepts.get(key)
            if not parent or not parent.entry:
                pending = self.pending.get(phrase)
                target_pending = self.pending_targets.get(key)
                if (
                    pending
                    and target_pending
                    and pending.target_id == target_pending.id
                    and _same(item, pending)
                ):
                    line.mark("duplicate", "Такое предложение уже на проверке")
                    return
                line.mark(
                    "conflict", "Нет действующего понятия. Добавьте строку с его названием без синонима."
                )
                return
            concept = parent.entry
            if (item.code and term_key(item.code) != term_key(concept.code or "")) or (
                item.unit and not _equal_unit(item.unit, concept.unit)
            ):
                line.mark("conflict", f"Код или единица не совпадают со строкой {parent.line}.")
                return
            item.target_id = concept.id
            item.code, item.unit, item.label = concept.code, concept.unit, concept.label
        else:
            # При переименовании сохраняется первоначальный локальный идентификатор UUIDv5.
            generated = re.fullmatch(r"local:[0-9a-f]{12}5[0-9a-f]{3}[89ab][0-9a-f]{15}", item.code or "")
            if not generated or item.fact_type == "diagnosis":
                item.code = _code(item.fact_type, item.code)
            item.unit = _unit(item.fact_type, item.unit)
        if pending := self.pending.get(phrase):
            if _same(item, pending) and item.target_id == pending.target_id:
                line.mark("duplicate", "Такое предложение уже на проверке")
            else:
                line.mark("conflict", "Другая запись с таким названием ожидает проверки.")
            return
        self.check.check(item)
        old = self.names.get(phrase)
        if old is not None:
            if (
                old.entry
                and _same(item, old.entry)
                and item.code == old.entry.code
                and item.unit == old.entry.unit
            ):
                line.mark("duplicate", f"Повтор строки {old.line}")
                return
            old.mark("conflict", f"Несовместимые данные в строке {line.line}.")
            line.mark("conflict", f"Несовместимые данные в строке {old.line}.")
            return
        if reserved := reserved_code(item):
            ck = item.fact_type, term_key(reserved)
            if old := self.codes.get(ck):
                old.mark("conflict", f"Код совпадает со строкой {line.line}.")
                line.mark("conflict", f"Код совпадает со строкой {old.line}.")
                return
            self.codes[ck] = line
        self.names[phrase] = line
        if not item.alias:
            self.concepts[key] = line
        line.entry = item
        line.values.update(label=item.label, code=item.code, unit=item.unit)
        line.message = "Новый синоним" if item.alias else "Новое понятие"
