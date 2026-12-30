"""Обмен текстами рекомендаций и их реквизитами, без преобразования в правила."""

import csv
import io
import re

from pydantic import ValidationError

from .import_guidelines import MAX_BYTES, EvidenceLevel, Guideline, Item, parse_document

HEADER = ("guideline_id", "title", "version", "source_file", "pages")
COLUMNS = (
    *HEADER,
    "id",
    "section_no",
    "section",
    "page",
    "uur",
    "udd",
    "text",
    "comment",
    "continues",
    "source_section",
)
OPTIONAL = {"continues", "source_section", "comment"}


def _cell(value: str | int | None):
    # Экранируем также исходный апостроф. При повторном ввозе убирается только один служебный знак.
    if isinstance(value, str) and (value.startswith("'") or value.lstrip().startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value


def _unescape(value: str):
    if value.startswith("'") and (
        value[1:].startswith("'") or value[1:].lstrip().startswith(("=", "+", "-", "@"))
    ):
        return value[1:]
    return value


def export_csv(document: Guideline | None = None) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(COLUMNS)
    if document:
        metadata = {**document.model_dump(exclude={"id", "items"}), "guideline_id": document.id}
        for item in document.items:
            row = {**metadata, **item.model_dump()}
            writer.writerow(_cell(row[key]) for key in COLUMNS)
    return output.getvalue().encode("utf-8-sig")


def _header(source: str):
    for delimiter in (";", ",", "\t"):
        reader = csv.reader(io.StringIO(source, newline=""), delimiter=delimiter, strict=True)
        try:
            head = [key.strip().lower() for key in next(reader, [])]
        except csv.Error:
            continue
        if len(set(head)) == len(head) and set(COLUMNS) - OPTIONAL <= set(head) <= set(COLUMNS):
            return reader, head
    raise ValueError("Проверьте заголовок CSV по шаблону. Не должно быть лишних и повторяющихся столбцов.")


def _number(raw: str, column: str, line: int) -> int:
    if not re.fullmatch(r"[0-9]{1,9}", raw.strip()):
        raise ValueError(f"Строка {line}. В поле {column} укажите целое число.")
    return int(raw)


def _evidence_level(raw: str, line: int) -> EvidenceLevel:
    if raw.strip() == "not_stated":
        return "not_stated"
    if not re.fullmatch(r"[0-9]{1,9}", raw.strip()) or not 1 <= int(raw) <= 5:
        raise ValueError(f"Строка {line}. Для УДД укажите число от 1 до 5 или not_stated при отсутствии в оригинале.")
    return int(raw)


def parse_csv(raw: bytes) -> Guideline:
    if not raw or len(raw) > MAX_BYTES or b"\0" in raw:
        raise ValueError("Нужен непустой текстовый CSV размером до 16 МиБ.")
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        if raw.startswith(b"\xef\xbb\xbf"):
            raise ValueError("Файл с меткой UTF-8 повреждён.") from None
        try:
            source = raw.decode("cp1251")
        except UnicodeDecodeError:
            raise ValueError("Сохраните таблицу в UTF-8 и повторите проверку.") from None
    reader, head = _header(source)
    metadata = None
    items = []
    ids = set()
    try:
        while True:
            line = reader.line_num + 1
            fields = next(reader, None)
            if fields is None:
                break
            if not fields:
                continue
            if len(items) >= 10000:
                raise ValueError("В одной редакции не может быть больше 10 000 пунктов.")
            if len(fields) != len(head):
                raise ValueError(f"Строка {line}. Число столбцов не совпадает с заголовком.")
            row = {key: _unescape(value) for key, value in zip(head, fields, strict=True)}
            current = {key: row.pop(key) for key in HEADER}
            if metadata is not None and current != metadata:
                raise ValueError(f"Строка {line}. Реквизиты рекомендации отличаются от первой строки.")
            metadata = current
            row["continues"] = row.get("continues") or None
            row["source_section"] = row.get("source_section") or None
            row.setdefault("comment", "")
            try:
                item = Item.model_validate(
                    {
                        **row,
                        "udd": _evidence_level(row["udd"], line),
                        "page": _number(row["page"], "страница", line),
                    }
                )
            except ValidationError as exc:
                field = exc.errors(include_input=False)[0]["loc"][0]
                raise ValueError(f"Строка {line}. Проверьте поле {field}.") from None
            if item.id in ids:
                raise ValueError(f"Строка {line}. Номер пункта повторяется.")
            if item.continues and item.continues not in ids:
                raise ValueError(f"Строка {line}. Укажите номер одного из предыдущих пунктов.")
            if item.page > _number(metadata["pages"], "страниц в документе", line):
                raise ValueError(f"Строка {line}. Страница выходит за пределы документа.")
            ids.add(item.id)
            items.append(item)
    except csv.Error:
        raise ValueError(f"Ошибка в строке {reader.line_num}. Проверьте кавычки и длину полей.") from None
    if not metadata or not items:
        raise ValueError("В CSV нет пунктов рекомендации.")
    try:
        document = Guideline(
            id=metadata["guideline_id"],
            title=metadata["title"],
            version=metadata["version"],
            pages=_number(metadata["pages"], "страниц в документе", 2),
            source_file=metadata["source_file"],
            items=items,
        )
    except ValidationError:
        raise ValueError("Проверьте код, название, редакцию и число страниц в CSV.") from None
    return parse_document(document.model_dump_json(exclude_none=True).encode(), "source.json")
