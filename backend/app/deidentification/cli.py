"""Подготовка, просмотр и подтверждение обезличенного пакета на рабочем месте."""

import argparse
import csv
import hashlib
import io
import json
import re
import secrets
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

from app.content import get_content, normalize
from app.deidentification.masking import (
    CODE,
    PRIVATE_HEADER,
    _date_matches,
    ambiguous_alias,
    date_warnings,
    digest,
    field_terms,
    redact,
    verify_package,
)
from app.ingest.delimited import DelimiterError, read_rows
from app.ingest.readers import ReadError, decode_text, read_docx, read_pdf


class PreparationError(ValueError):
    """Диагностика, которую можно показать в консоли без исходных данных."""


_KINDS = (
    (r"саммари|выписк", "выписка"),
    (
        r"(транскрипт|интервью|беседа).*(матер|отц|отеч|родител|родствен|супруг|сестр|брат)",
        "беседа родственника",
    ),
    (r"транскрипт|интервью|беседа", "беседа"),
    (r"первичн.*при[её]м|осмотр психиатра", "осмотр психиатра"),
    (r"консультац", "консультация"),
)


def _walk(root: Path):
    """Не пропускаем скрытые файлы, недоступные каталоги и ссылки."""
    for path in sorted(root.iterdir()):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Ссылки в пакете не допускаются")
        if path.is_dir():
            yield from _walk(path)
        elif path.is_file():
            yield path
        else:
            raise ValueError("Неподдерживаемый тип файла")


def _document(path: Path):
    # Здесь нет сетевых читалок, даже когда сервер настроен на внешний конвертер.
    if path.suffix.lower() == ".pdf":
        return read_pdf(path.read_bytes())
    if path.suffix.lower() == ".docx":
        return read_docx(path.read_bytes())
    if path.suffix.lower() in {".txt", ".md"}:
        return decode_text(path.read_bytes()).replace(r"\.", ".")
    raise PreparationError("Неизвестный формат исходного файла. Поддерживаются TXT, MD, DOCX, PDF, CSV и XLSX")


def _rows(path: Path):
    if path.suffix.lower() == ".csv":
        text = decode_text(path.read_bytes())
        yield from read_rows(text)
        return
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, keep_links=False)
    try:
        if len(book.sheetnames) != 1 or len(book.worksheets) != 1:
            raise PreparationError("Подготовьте по одному листу в файле")
        # У сторонних программ бывает неверная граница заполненной области листа.
        book.active.reset_dimensions()
        for row in book.active.rows:
            if any(cell.data_type in {"f", "e"} for cell in row):
                raise PreparationError("Вместо формул и ошибок экспортируйте проверенные значения")
            yield ["" if cell.value is None else str(cell.value) for cell in row]
    finally:
        book.close()


def _key(value: str):
    return " ".join(value.casefold().replace("ё", "е").split())


def _column(value: str):
    label = normalize(value)
    if re.fullmatch(
        r"ф\.?\s*и\.?\s*о\.?(?: пациента)?|имя(?: \(псевдоним\)| пациента)?|псевдоним|"
        r"фамилия имя отчество|name|full name|patient name",
        label,
    ):
        return "имя"
    if label in {"timestamp", "дата заполнения", "дата и время заполнения"}:
        return "отметка времени"
    return label


def _timestamp(value: str, shift: int):
    """Метка формы может быть числом Excel или датой с дробными секундами."""
    raw = value.strip()
    if not raw:
        return ""
    matches = list(_date_matches(raw))
    if matches and matches[0][0] == 0:
        _, end, day = matches[0]
        clock = raw[end:].strip().removeprefix("T") or "00:00:00"
        if not re.fullmatch(r"\d{1,2}:\d\d(?::\d\d(?:[.,]\d+)?)?", clock):
            raise PreparationError("Уточните время заполнения")
        clock = re.split("[.,]", clock)[0]
        try:
            stamp = datetime.combine(
                day,
                datetime.strptime(clock, "%H:%M:%S" if clock.count(":") == 2 else "%H:%M").time(),
            )
        except ValueError:
            raise PreparationError("Уточните время заполнения") from None
    elif re.fullmatch(r"\d{1,5}(?:[.,]\d+)?", raw):
        stamp = datetime(1899, 12, 30) + timedelta(days=float(raw.replace(",", ".")))
    else:
        raise PreparationError("Уточните дату заполнения")
    return (stamp + timedelta(days=shift)).strftime("%d.%m.%Y %H:%M:%S")


def _table(path, profile):
    rows = iter(_rows(path))
    header = next(rows, [])
    while header and not header[-1].strip():
        header.pop()
    columns = [_column(h) for h in header]
    if not columns or "" in columns or len(set(columns)) != len(columns):
        raise PreparationError("Проверьте пустые или повторяющиеся колонки таблицы")
    content = get_content()
    unknown = [
        i for i, h in enumerate(columns, 1) if h not in content.column_roles and h not in content.item_index
    ]
    if any(
        re.search(r"\b(?:имя|фио|фамилия|отчество|псевдоним|пациент|name|alias)\b", columns[i - 1])
        for i in unknown
    ):
        raise PreparationError("Не удалось определить колонку пациента. Объедините идентификаторы в колонке «Имя»")
    col = columns.index("имя") if "имя" in columns else None
    if col is None and profile.get("single_patient_tables") is not True:
        raise PreparationError("Без колонки имени требуется явное подтверждение таблицы одного пациента")
    aliases = {_key(v) for v in profile["aliases"] if v.strip()}
    labels = {"имя": "Имя", "отметка времени": "Отметка времени"}
    private = [i - 1 for i in unknown if PRIVATE_HEADER.search(columns[i - 1])]
    selected = [[labels.get(h, v) for h, v in zip(columns, header, strict=True)]]
    skipped = kept = 0
    for row in rows:
        if any(v.strip() for v in row[len(header) :]):
            raise PreparationError("В строке больше значений, чем колонок")
        row = (row + [""] * len(header))[: len(header)]
        if not any(v.strip() for v in row) or col is not None and _key(row[col]) not in aliases:
            skipped += 1
            continue
        if col is not None:
            row[col] = profile["code"]
        for i in private:
            if row[i].strip():
                row[i] = "[скрыто]"
        selected.append(row)
        kept += 1
    if not kept:
        raise PreparationError("Нет строк выбранного пациента, проверьте aliases")
    warnings = []
    if unknown:
        warnings.append("Колонки вне справочника (по номеру): " + ", ".join(map(str, unknown)))
    if private:
        warnings.append("Скрыты значения персональных колонок: " + ", ".join(str(i + 1) for i in private))
    items = [content.item_index[h] for h in columns if h in content.item_index]
    if len(set(items)) != len(items):
        raise PreparationError("Один вопрос представлен несколькими колонками")
    if not items:
        warnings.append("Вопросы из справочника не найдены. Проверьте формат анкеты.")
    for instrument in content.instruments.values():
        count = sum(code == instrument.code for code, _ in items)
        if 0 < count < instrument.item_count:
            warnings.append(f"{instrument.code}: найдено пунктов {count} из {instrument.item_count}.")
    return selected, {"отобрано": kept, "пропущено": skipped, "замечания": warnings}


def _render(body, terms, shift):
    if isinstance(body, str):
        return redact(body, terms, shift)
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    columns = [_column(h) for h in body[0]]
    for index, row in enumerate(body):
        result = []
        for column, value in zip(columns, row, strict=True):
            if column == "имя":
                result.append(value)
            elif index and column == "отметка времени":
                result.append(_timestamp(value, shift))
            else:
                active = field_terms(column, terms, value if index else None)
                result.append(redact(value, active, shift))
        writer.writerow(result)
    return output.getvalue()


def _ner():
    from app.deidentification.recognition import build_recognizer

    return build_recognizer()


def _entities(body, recognize):
    if isinstance(body, str):
        yield from recognize(body)
    else:
        for index, row in enumerate(body):
            for value in row:
                yield from recognize(value, header=index == 0)


def _verify(code, files, token, terms, recognize):
    verify_package(code, files, token, terms)
    if recognize:
        if recognize(code):
            raise ValueError("Проверьте код пациента")
        for name, data in files:
            text = data.decode("utf-8")
            body = csv.reader(io.StringIO(text, newline=""), strict=True) if name.endswith(".csv") else text
            if any(_entities(body, recognize)):
                raise ValueError("После замены остались распознанные сущности")


def _profile(path):
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    if (
        not CODE.fullmatch(profile["code"])
        or type(profile["shift"]) is not int
        or not 1 <= abs(profile["shift"]) <= 3650
    ):
        raise ValueError("Проверьте код и сдвиг дат")
    for key in ("terms", "aliases"):
        if not isinstance(profile[key], list) or any(
            not isinstance(s, str) or not s.strip() for s in profile[key]
        ):
            raise ValueError("Проверьте словарь и имена")
    if not profile["terms"]:
        raise ValueError("Укажите локальный словарь пациента")
    # Отдельная запись переживает редактирование словаря и замену файла профиля.
    state = path.parent / (".shift-" + profile["code"] + ".json")
    if not state.exists():
        _write(state, profile["shift"])
    if json.loads(state.read_bytes()) != profile["shift"]:
        raise ValueError("Изменён постоянный сдвиг дат для этого кода")
    return profile


def _review(report, code, token):
    lines = [
        f"Пациент {code}. Проверьте все {len(report)} документов.",
        "Сверьте даты и текст, убедитесь в отсутствии сведений о других людях и персональных данных.",
    ]
    for index, item in enumerate(report, 1):
        lines.extend(["", f"=== {index}. {item['источник']} → {item['файл']} ==="])
        lines.extend(f"Проверить: {warning}" for warning in item.get("замечания", []))
        if "отобрано" in item:
            lines.append(f"Строк отобрано: {item['отобрано']}, пропущено: {item['пропущено']}")
            rows = csv.reader(io.StringIO(item["текст"], newline=""))
            header = next(rows)
            for number, row in enumerate(rows, 1):
                lines.append(f"Заполнение {number}")
                lines.extend(f"  {key} → {value}" for key, value in zip(header, row, strict=True))
        else:
            lines.append(item["текст"])
    lines.extend(["", "Код подтверждения после проверки всех документов", token])
    return "\n".join(lines)


def prepare(source: Path, profile_path: Path, work: Path, natasha=False):
    if work.resolve().is_relative_to(source.resolve()) or profile_path.resolve().is_relative_to(source.resolve()):
        raise ValueError("Держите профиль и результат отдельно от исходной папки")
    profile = _profile(profile_path)
    shift, code = profile["shift"], profile["code"]
    # Одиночная буква и числовой псевдоним могут совпасть с полом, баллом или дозой.
    # В колонке имени они всегда заменяются кодом. Для поиска в тексте есть явный словарь.
    terms = profile["terms"] + [a for a in profile["aliases"] if not ambiguous_alias(a)]
    recognize = _ner() if natasha else None
    work.mkdir(mode=0o700, parents=True, exist_ok=False)
    out = work / "out"
    out.mkdir()
    report = []

    sources = []
    for path in _walk(source):
        key = secrets.token_hex(8)
        # Сервер ищет дату в любом месте имени, в том числе в случайном ключе.
        while re.search(r"\d{8}", key):
            key = secrets.token_hex(8)
        details = {"замечания": []}
        if path.suffix.lower() in {".xlsx", ".csv"}:
            name = f"анкета {key}.csv"
            body, details = _table(path, profile)
        else:
            kind = next(
                (label for pattern, label in _KINDS if re.search(pattern, path.stem, re.IGNORECASE)),
                "документ",
            )
            when = ""
            dates = list(_date_matches(path.stem))
            if len(dates) > 1:
                details["замечания"].append(
                    "В имени несколько дат. Дату документа укажите вручную с учётом сдвига."
                )
            elif dates:
                shifted = dates[0][2] + timedelta(days=shift)
                if not 1900 <= shifted.year <= 2100:
                    raise ValueError("Дата имени файла вне диапазона программы")
                when = " " + shifted.isoformat()
            name = f"{kind} {key}{when}.txt"
            body = _document(path)
            if kind == "документ" and not get_content().match_text(body):
                details["замечания"].append("Вид документа по имени и началу текста не определён.")
        values = [body] if isinstance(body, str) else (v for row in body for v in row)
        details["замечания"].extend(sorted({warning for value in values for warning in date_warnings(value)}))
        if len(terms) < len(profile["terms"]) + len(profile["aliases"]):
            details["замечания"].append("Сверьте неоднозначные псевдонимы вне колонки имени со словарём.")
        sources.append((path, name, body, details))
    if recognize:
        # Упоминание может быть распознано только по контексту в другом документе.
        found = {term for _, _, body, _ in sources for term in _entities(body, recognize)}
        terms.extend(sorted(found))
    for path, name, body, details in sources:
        text = _render(body, terms, shift)
        (out / name).write_bytes(text.encode())
        report.append(
            {
                "источник": str(path.relative_to(source)),
                "файл": name,
                "текст": text,
                **details,
            }
        )
    files = _read_out(work)
    token = digest(code, files)
    _verify(code, files, token, terms, recognize)
    review = _review(report, code, token).encode()
    (work / "review.txt").write_bytes(review)
    _write(
        work / "report.json",
        {"код": code, "проверка": token, "документы": report, "natasha": natasha},
    )
    _write(
        work / "local.json",
        {
            "terms": terms,
            "code": code,
            "digest": token,
            "review_hash": hashlib.sha256(review).hexdigest(),
            "report_hash": hashlib.sha256((work / "report.json").read_bytes()).hexdigest(),
        },
    )
    return token


def _read_out(work):
    folder = work / "out"
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("Недопустимая папка")
    return [(path.relative_to(folder).as_posix(), path.read_bytes()) for path in _walk(folder)]


def _write(path, obj):
    with path.open("x", encoding="utf-8") as file:
        json.dump(obj, file, ensure_ascii=False, indent=2)


def approve(work: Path, confirmation: str):
    local = json.loads((work / "local.json").read_text(encoding="utf-8"))
    raw = (work / "report.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != local["report_hash"] or (
        hashlib.sha256((work / "review.txt").read_bytes()).hexdigest() != local["review_hash"]
    ):
        raise ValueError("Отчёт был изменён")
    report = json.loads(raw)
    files = _read_out(work)
    code = local["code"]
    if (
        confirmation != local["digest"]
        or report["проверка"] != confirmation
        or report["код"] != code
        or sorted((item["файл"], item["текст"].encode()) for item in report["документы"]) != files
    ):
        raise ValueError("Отчёт не соответствует подтверждению")
    _verify(code, files, confirmation, local["terms"], _ner() if report["natasha"] else None)
    _write(
        work / "approved.deidentified.json",
        {
            "version": 1,
            "code": code,
            "approval": confirmation,
            "files": [{"name": name, "text": data.decode()} for name, data in files],
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("prepare")
    build.add_argument("source", type=Path)
    build.add_argument("profile", type=Path)
    build.add_argument("work", type=Path)
    build.add_argument("--natasha", action="store_true")
    confirm = commands.add_parser("approve")
    confirm.add_argument("work", type=Path)
    try:
        args = parser.parse_args()
        if args.action == "prepare":
            prepare(args.source, args.profile, args.work, args.natasha)
            print("Прочитайте review.txt целиком и сверьте каждый документ с оригиналом.")
        else:
            approve(
                args.work,
                input("Если проверили отчёт, введите код из конца review.txt: ").strip(),
            )
            print("Для передачи выберите только approved.deidentified.json.")
    except (PreparationError, ReadError, DelimiterError) as error:
        parser.exit(1, f"Пакет не создан. {error}\n")
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        ImportError,
        csv.Error,
        zipfile.BadZipFile,
        ElementTree.ParseError,
    ) as error:
        parser.exit(
            1,
            f"Пакет не создан ({type(error).__name__}). Проверьте профиль, файлы и зависимости.\n",
        )


if __name__ == "__main__":
    main()
