"""Таблицы опросников в виде «одна строка — одно заполнение» (выгрузка Google Forms).

Колонки распознаются по тексту пунктов действующей редакции и служебным
заголовкам из table_columns.csv. В одном файле может быть несколько опросников.
Текстовые ответы сверяются с ключом каждой редакции отдельно.
"""

import csv
import io
import math
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree.ElementTree import ParseError

import pandas as pd
from sqlalchemy.orm import Session

from ..content import Content, normalize
from ..instruments import scoring_key
from .delimited import DelimiterError, read_rows
from .readers import ReadError, decode_text

_EXCEL_EPOCH = datetime(1899, 12, 30)
_TS_FORMATS = ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d")


def confirmation_issue(value: dict, db: Session | None = None) -> str | None:
    """Сверить текст, ответы и сумму с ключом, действовавшим при загрузке."""
    if value.get("demo_total") is not None:
        return "Учебная форма. Сумма показана для проверки примера и не используется в гипотезах."
    inst, scale = scoring_key(value, db)
    if not inst:
        return "Не найдена версия опросника, по которой получен результат. Сверьте источник и версию."
    if inst.scoring != "sum" or not inst.answer_scale or not scale or any(score is None for _, score in scale.values()):
        return "В этой версии нет ключа для подсчёта суммы. Ответы доступны для просмотра."
    if value.get("answer_scale") != inst.answer_scale:
        return "Шкала ответов отличается от закреплённой версии. Сверьте исходную таблицу."
    if not value.get("complete") or value.get("issues") or value.get("demo_domains"):
        return "Проверьте полноту ответов и замечания к исходной строке."
    items = value.get("items") or []
    if not isinstance(items, list) or len(items) != inst.item_count:
        return "Количество пунктов не совпадает с версией опросника. Сверьте таблицу."
    if any(not isinstance(item, dict) or type(item.get("no")) is not int for item in items):
        return "Проверьте номера пунктов в исходной таблице."
    if {item["no"] for item in items} != set(inst.items):
        return "Пункты пропущены или повторяются. Сверьте номера с исходной таблицей."
    for item in items:
        title = item.get("text")
        if not isinstance(title, str) or normalize(title) != normalize(inst.items[item["no"]]):
            return f"Текст пункта {item['no']} отличается от этой версии опросника. Сверьте заголовки таблицы."
        answer = item.get("answer")
        key = scale.get(normalize(answer)) if isinstance(answer, str) else None
        if not key or type(item.get("score")) is not int or item["score"] != key[1]:
            return f"Ответ или балл пункта {item['no']} расходится с ключом. Проверьте исходную строку."
    total = value.get("total")
    if type(total) is not int or value.get("stated_total") not in (None, total) or total != sum(item["score"] for item in items):
        return "Проверьте итог в таблице и сумму баллов по пунктам."
    return None


def can_confirm(value: dict, db: Session | None = None) -> bool:
    return confirmation_issue(value, db) is None


@dataclass
class ItemAnswer:
    item_no: int
    header: str
    answer: str | None
    score: int | None


@dataclass
class InstrumentResult:
    code: str
    answers: list[ItemAnswer] = field(default_factory=list)
    total: int | None = None
    stated_total: int | None = None
    issues: list[str] = field(default_factory=list)
    demo_domains: dict[str, int] = field(default_factory=dict)
    demo_total: int | None = None

    @property
    def complete(self) -> bool:
        return all(a.answer is not None for a in self.answers)


@dataclass
class TableResponse:
    sheet_row: int
    timestamp: datetime | None
    alias: str | None
    cells: list[tuple[str, str]]
    instruments: dict[str, InstrumentResult]
    extras: dict[str, str]
    issues: list[str] = field(default_factory=list)


@dataclass
class ParsedTable:
    responses: list[TableResponse]
    instruments: list[str]
    unmapped_columns: list[str]
    skipped_rows: list[str]
    issues: list[str]


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or str(value).strip() == ""


def _to_timestamp(value) -> datetime | None:
    if _is_blank(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or not 1 <= value < 73416:
            return None
        return (_EXCEL_EPOCH + timedelta(days=float(value))).replace(microsecond=0)
    text = str(value).strip()
    try:
        return _to_timestamp(float(text.replace(",", ".")))
    except ValueError:
        pass
    for fmt in _TS_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _display(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


class TableError(ValueError):
    pass


def _read_csv(data: bytes) -> pd.DataFrame:
    """Строки выгрузки бывают длиннее заголовка за счёт пустых полей в конце: их
    отбрасываем. Иначе pandas сделал бы лишние поля индексом и сдвинул колонки."""
    rows = list(read_rows(decode_text(data)))
    if not rows:
        return pd.DataFrame()
    header, body = rows[0], []
    for line_no, row in enumerate(rows[1:], start=2):
        extra = row[len(header):]
        if any(v.strip() for v in extra):
            raise TableError(f"строка {line_no}: значений больше, чем колонок в заголовке")
        row = row[: len(header)] + [""] * (len(header) - len(row))
        body.append([v if v.strip() else None for v in row])
    return pd.DataFrame(body, columns=header, dtype=object)


def read_table(file_name: str, data: bytes) -> pd.DataFrame:
    try:
        if Path(file_name).suffix.lower() == ".csv":
            df = _read_csv(data)
        else:
            with pd.ExcelFile(io.BytesIO(data), engine="openpyxl") as book:
                if len(book.sheet_names) != 1:
                    raise TableError("разделите книгу на файлы по одному листу")
                # Сохраняем исходные заголовки. Автопереименование дублей скрывало повтор пункта.
                rows = book.parse(header=None, dtype=object, keep_default_na=False)
                if rows.empty:
                    raise TableError("таблица пуста")
                df = rows.iloc[1:].copy()
                df.columns = rows.iloc[0].tolist()
                df.reset_index(drop=True, inplace=True)
    except (TableError, DelimiterError, ReadError):
        raise
    except (ValueError, KeyError, OSError, csv.Error, ParseError, zipfile.BadZipFile, OverflowError) as exc:
        raise TableError("проверьте формат и целостность таблицы") from exc
    if any("\x00" in str(cell) for cell in df.columns) or any(
        "\x00" in str(cell) for row in df.itertuples(index=False, name=None) for cell in row
    ):
        raise TableError("неподдерживаемая кодировка таблицы")
    df = df.replace(r"^\s*$", None, regex=True).dropna(how="all")
    if df.empty:
        raise TableError("в таблице нет заполнений")
    if any(not str(title).strip() and df.iloc[:, position].notna().any()
           for position, title in enumerate(df.columns)):
        raise TableError("найдена заполненная колонка без заголовка")
    return df


def _alias_column(headers: list[str], content: Content) -> int | None:
    for col, header in enumerate(headers):
        role = content.column_roles.get(normalize(header))
        if role and role.role == "patient_alias":
            return col
    return None


@dataclass
class TableNames:
    has_name_column: bool
    names: list[tuple[str, int]]  # (имя, сколько строк) в порядке первого появления
    unnamed_rows: int


def table_names(file_name: str, data: bytes, content: Content) -> TableNames:
    """Имена из колонки имени — чтобы выбрать пациента до загрузки, не открывая таблицу."""
    df = read_table(file_name, data)
    col = _alias_column([str(c).strip() for c in df.columns], content)
    if col is None:
        return TableNames(False, [], len(df))
    counts: dict[str, int] = {}
    shown: dict[str, str] = {}
    unnamed = 0
    for value in df.iloc[:, col]:
        if _is_blank(value):
            unnamed += 1
            continue
        name = _display(value)
        key = normalize(name)
        shown.setdefault(key, name)
        counts[key] = counts.get(key, 0) + 1
    return TableNames(True, [(shown[k], n) for k, n in counts.items()], unnamed)


def parse_table(file_name: str, data: bytes, content: Content, aliases: list[str]) -> ParsedTable:
    df = read_table(file_name, data)
    headers = [str(c).strip() for c in df.columns]

    item_cols: dict[str, list[tuple[int, int, str]]] = {}  # опросник -> [(колонка, номер пункта, заголовок)]
    role_cols: dict[str, list[tuple[int, str | None]]] = {}
    unmapped = []
    for col, header in enumerate(headers):
        key = normalize(header)
        if key in content.item_index:
            code, no = content.item_index[key]
            item_cols.setdefault(code, []).append((col, no, header))
        elif key in content.column_roles:
            role = content.column_roles[key]
            role_cols.setdefault(role.role, []).append((col, role.instrument))
        elif not header.lower().startswith("unnamed"):
            unmapped.append(header)

    issues = []
    for code, cols in item_cols.items():
        expected = content.instruments[code].item_count
        if len({no for _, no, _ in cols}) != len(cols):
            raise TableError(f"{code}: один и тот же пункт встречается в нескольких колонках")
        if len(cols) != expected:
            issues.append(f"{code}: найдено {len(cols)} пунктов из {expected}")
    if not item_cols:
        issues.append("ни одна колонка не совпала с пунктами известных опросников")

    for role in ("patient_alias", "timestamp"):
        if len(role_cols.get(role, [])) > 1:
            raise TableError("в таблице повторяется колонка имени или времени")
    alias_keys = {normalize(a) for a in aliases}
    ts_col = role_cols.get("timestamp", [(None, None)])[0][0]
    alias_col = role_cols.get("patient_alias", [(None, None)])[0][0]

    responses, skipped = [], []
    if alias_col is not None and not alias_keys:
        names = {normalize(_display(v)) for v in df.iloc[:, alias_col] if not _is_blank(v)}
        if len(names) > 1:
            raise TableError("выберите, чьи ответы загрузить из таблицы")
        alias_keys = names
    for number, row in zip(df.index, df.itertuples(index=False, name=None), strict=True):
        row_pos = number + 2
        values = list(row)
        alias = None if alias_col is None or _is_blank(values[alias_col]) else _display(values[alias_col])
        if alias_col is not None and alias_keys and (alias is None or normalize(alias) not in alias_keys):
            skipped.append(f"строка {row_pos}: имя «{alias or ''}» не относится к пациенту")
            continue

        ts = None if ts_col is None else _to_timestamp(values[ts_col])
        resp = TableResponse(
            sheet_row=row_pos,
            timestamp=ts,
            alias=alias,
            cells=[],
            instruments={},
            extras={},
        )
        if ts is None:
            resp.issues.append("нет отметки времени")
        for col, header in enumerate(headers):
            if not _is_blank(values[col]):
                shown = ts.isoformat(sep=" ") if col == ts_col and ts else _display(values[col])
                resp.cells.append((header, shown))
        for col, _ in role_cols.get("extra", []):
            if not _is_blank(values[col]):
                resp.extras[headers[col]] = _display(values[col])

        for code, cols in item_cols.items():
            inst = content.instruments[code]
            scale = content.answer_scales.get(inst.answer_scale or "", {})
            result = InstrumentResult(code=code)
            demo = any(normalize(header).startswith("[демо] ") for _, _, header in cols)
            demo_scale_name = "demo_intensity" if inst.demo_domains else "demo_frequency"
            if demo:
                # Новые клинические ключи не применимы даже к частично демонстрационной форме.
                scale = {key: (label, None) for key, (label, _) in content.answer_scales.get(demo_scale_name, {}).items()}
                if not all(normalize(header).startswith("[демо] ") for _, _, header in cols):
                    result.issues.append("смешаны демонстрационные и обычные пункты")
            for col, no, header in sorted(cols, key=lambda c: c[1]):
                raw = values[col]
                if _is_blank(raw):
                    result.answers.append(ItemAnswer(no, header, None, None))
                    result.issues.append(f"пункт {no}: нет ответа")
                    continue
                answer = _display(raw)
                hit = scale.get(normalize(answer))
                if scale and hit is None:
                    result.issues.append(f"пункт {no}: ответ «{answer}» не из шкалы {inst.answer_scale}")
                result.answers.append(ItemAnswer(no, header, answer, hit[1] if hit else None))

            scores = [a.score for a in result.answers]
            if demo and not inst.demo_domains and len(cols) == inst.item_count and result.complete and not result.issues:
                # Для демонстрационного экспорта есть отдельная шкала. Клиническая сумма остаётся пустой.
                demo_scale = content.answer_scales.get(demo_scale_name, {})
                demo_scores = [demo_scale.get(normalize(a.answer), (None, None))[1] for a in result.answers]
                if None not in demo_scores:
                    result.demo_total = sum(demo_scores)
            if (inst.demo_domains and len(cols) == inst.item_count and result.complete and not result.issues
                    and all(normalize(a.header).startswith("[демо] ") for a in result.answers)):
                # Техническая демонстрация структуры пилота, без клинической интерпретации.
                demo_scale = content.answer_scales.get("demo_intensity", {})
                for answer in result.answers:
                    domain = inst.demo_domains[answer.item_no]
                    score = demo_scale.get(normalize(answer.answer), (None, None))[1]
                    if score is None:
                        result.demo_domains.clear()
                        break
                    result.demo_domains[domain] = result.demo_domains.get(domain, 0) + score
            if not demo and inst.scoring == "sum" and len(scores) == inst.item_count and None not in scores:
                result.total = sum(scores)
            elif len(scores) != inst.item_count:
                result.issues.append(f"неполная форма: найдено пунктов {len(scores)} из {inst.item_count}")
            elif result.complete and not result.issues and not result.demo_domains and result.demo_total is None:
                result.issues.append("ключ подсчёта не задан: сумма не рассчитана")

            for col, target in role_cols.get("stated_total", []):
                if target == code and not _is_blank(values[col]):
                    try:
                        total = float(values[col])
                        if not total.is_integer():
                            raise ValueError()
                        result.stated_total = int(total)
                    except (TypeError, ValueError, OverflowError):
                        result.issues.append(f"сумма в таблице «{values[col]}» не число")
            if result.stated_total is not None and result.total is not None and result.stated_total != result.total:
                result.issues.append(
                    f"сумма в таблице {result.stated_total} не совпадает с расчётной {result.total}"
                )
            resp.instruments[code] = result
        responses.append(resp)

    if aliases and not responses:
        issues.append("нет строк, относящихся к пациенту")
    return ParsedTable(
        responses=responses,
        instruments=sorted(item_cols),
        unmapped_columns=unmapped,
        skipped_rows=skipped,
        issues=issues,
    )
