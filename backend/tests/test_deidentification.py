"""Автономные проверки на вымышленных источниках без сети и базы данных."""

import csv
import io
import json
import socket
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.content import get_content
from app.deidentification.cli import approve, prepare
from app.deidentification.masking import (
    digest,
    original_span,
    redact,
    scan,
    verify_package,
)
from app.ingest.delimited import read_rows
from app.ingest.splitters import find_date


@pytest.mark.parametrize(
    "source,expected",
    [
        ("20022024 20240220", "20240301 20240301"),
        ("2024-01-03-2024-02-01", "2024-01-13-2024-02-11"),
        ("11.11.2020-01.02.2021", "21.11.2020-11.02.2021"),
        ("12–18.05.2024", "22.05.2024–28.05.2024"),
        ("с 30.12 по 04.01.2025", "с 09.01.2025 по 14.01.2025"),
        ("Номер 3 - 10.01.2025", "Номер 3 - 20.01.2025"),
    ],
)
def test_shift_intervals(source, expected):
    assert redact(source, [], 10) == expected


def test_names_and_dictionary_variants():
    raw = "Ян и Ия, Надежда и Вера, АД 120/80. ПОСЕЛОК Демоград."
    terms = ["Посёлок Демоград"]
    masked = redact(raw, terms, 10)
    assert masked == "[скрыто] и [скрыто], [скрыто] и [скрыто], АД 120/80. [скрыто]."
    assert "dictionary" in scan(raw, terms)
    assert not scan(masked, terms)


@pytest.mark.parametrize(
    "source",
    [
        "Ф. И. О.: ВЫДУМАНОВ ЧЖОУ ЛИНЬ",
        "Ф.И.О. Тестова М.А.",
        "ВЫДУМАНОВ А. Б.",
        "Пациент: Чжоу Линь",
        "Врач: Гипотетиков",
        "Адрес: г. Выдуманск, ул. Солнечная, д. 5, кв. 8",
        "г.Выдуманск, ул.Солнечная, д.5, кв.6",
        "Паспорт серия 1234 № 567890",
    ],
)
def test_identifiers_keep_next_sentence(source):
    assert redact(source + ". Назначен сертралин 50 мг.", [], 10) == "[скрыто]. Назначен сертралин 50 мг."


def test_dictionary_boundaries_and_clinical_context():
    clinical = (
        "Основной диагноз F32.1. Пол: Ж. Боли в голове. В больнице назначен сертралин 50 мг. "
        "АД 120/80. Принимала 1/2 таблетки. 2024 г. Жалобы на сон. "
        "В клинике Сертралин назначен в дозе 50 мг. Проживает с матерью. Врач: Сертралин 50 мг."
    )
    terms = ["А", "Ли", "1", "А+Б"]
    assert redact(clinical, terms, 10) == clinical
    assert redact("А, Ли, А+Б, 11.01.2025", terms, 10) == "[скрыто], [скрыто], [скрыто], 21.01.2025"
    assert not scan(clinical, terms)
    assert redact("Курс с 1.2 по 2.3", [], 10) == "Курс с [скрыто] по [скрыто]"


def test_quoted_and_mixed_delimiters():
    assert list(read_rows('Имя;"Как Вы,\n""в целом""?"\r\nУчастник;Лучше')) == [
        ["Имя", 'Как Вы,\n"в целом"?'],
        ["Участник", "Лучше"],
    ]
    assert list(read_rows("Имя;Как Вы, в целом?\nУчастник;Лучше")) == [
        ["Имя", "Как Вы, в целом?"],
        ["Участник", "Лучше"],
    ]
    with pytest.raises(ValueError, match="разделитель"):
        list(read_rows("Имя;Что, когда?\nУчастник;Нет, вчера"))
    with pytest.raises(ValueError, match="структуру"):
        list(read_rows('Имя,Вопрос\nУчастник,"без конца'))


def test_alias_does_not_change_question_or_scale(tmp_path):
    source, profile, work = _case(tmp_path)
    profile.write_text(json.dumps(dict(json.loads(profile.read_bytes()), aliases=["Ли", "Нет", "АД", "Сертралин"])))
    (source / "визит.txt").write_text("Псевдоним: А. Жалоб нет. АД 120/80. Сертралин 50 мг.", encoding="utf-8")
    question = get_content().instruments["PRIMARY"].items[51]
    assert " ли " in question
    with (source / "форма.csv").open("w", encoding="utf-8", newline="") as file:
        csv.writer(file).writerows([["Имя", question, "Другое"], ["Ли", "Совсем нет", "Ли"]])
    approve(work, prepare(source, profile, work))
    files = json.loads((work / "approved.deidentified.json").read_bytes())["files"]
    assert "[скрыто]. Жалоб нет. АД 120/80. Сертралин 50 мг." in [f["text"] for f in files]
    table = next(f["text"] for f in files if f["name"].endswith(".csv"))
    assert list(csv.reader(io.StringIO(table))) == [
        ["Имя", question, "Другое"],
        ["Case01", "Совсем нет", "[скрыто]"],
    ]


def test_uncertain_dates_and_unknown_document_in_review(tmp_path):
    source, profile, work = _case(tmp_path)
    (source / "заметки.txt").write_text(
        "С апреля. В июле. Осенью. 22 марта, 20.02, 31.02.2024. Доза 12.5 мг. 10.02.2024.", encoding="utf-16"
    )
    approve(work, prepare(source, profile, work))
    review = (work / "review.txt").read_text(encoding="utf-8")
    assert "С апреля. В июле. Осенью. [скрыто], [скрыто], [скрыто]. Доза 12.5 мг. 20.02.2024." in review
    assert "Вид документа" in review and "без года" in review and "периоды" in review


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
@pytest.mark.parametrize("alias", ["Ли", "1", "А"])
def test_mixed_forms_and_private_columns(tmp_path, delimiter, alias):
    source, profile, work = _case(tmp_path)
    profile.write_text(json.dumps(dict(json.loads(profile.read_bytes()), aliases=[alias], single_patient_tables=True)))
    rows = [
        ["Ф. И. О.", "Timestamp", "Адрес", "Дата рождения", "[демо] PHQ-9, пункт 1", "Другое"],
        [alias, "20.02.2024", "Выдуманск", "01.01.1980", "1", "Принимала 1 мг"],
        [alias + "2", "21.02.2024", "Чужой город", "02.02.1980", "2", "Чужие сведения"],
    ]
    with (source / "форма.csv").open("w", encoding="cp1251", newline="") as file:
        csv.writer(file, delimiter=delimiter, quoting=csv.QUOTE_ALL).writerows(rows)
    approve(work, prepare(source, profile, work))
    review = (work / "review.txt").read_text(encoding="utf-8")
    assert "Колонки вне справочника" in review and "пропущено: 1" in review
    assert "PHQ9: найдено пунктов 1 из 9" in review
    files = json.loads((work / "approved.deidentified.json").read_bytes())["files"]
    table = next(f["text"] for f in files if f["name"].endswith(".csv"))
    assert list(csv.reader(io.StringIO(table))) == [
        ["Имя", "Отметка времени", *rows[0][2:]],
        ["Case01", "01.03.2024 00:00:00", "[скрыто]", "[скрыто]", "1", "Принимала 1 мг"],
    ]


@pytest.mark.parametrize("header", ["Имя,ФИО", "Имя,Имя", "Фамилия,Ответ", "Имя,,Ответ", "Ваше имя,Ответ"])
def test_ambiguous_columns_block_preparation_even_in_single_patient_mode(tmp_path, header):
    source, profile, work = _case(tmp_path)
    profile.write_text(json.dumps(dict(json.loads(profile.read_bytes()), single_patient_tables=True)))
    (source / "форма.csv").write_text(header + "\nУчастник 1,нет", encoding="utf-8")
    with pytest.raises(ValueError, match="колон"):
        prepare(source, profile, work)
    assert not (work / "review.txt").exists()


def test_docx_with_scan_blocks_partial_text(tmp_path):
    source, profile, work = _case(tmp_path)
    with zipfile.ZipFile(source / "анкета.docx", "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Заголовок</w:t></w:r></w:p><w:p><w:r><w:drawing/></w:r></w:p>"
            "</w:body></w:document>",
        )
    with pytest.raises(ValueError, match="изображения"):
        prepare(source, profile, work)
    assert not (work / "review.txt").exists()


@pytest.mark.parametrize("source", ["Имя,Ответ\nOther,нет", "Имя,Адрес\nCase01,Выдуманск", "Имя,Ответ\n"])
def test_wrong_patient_and_raw_address_in_package(source):
    files = [("анкета 1234567890abcdef.csv", source.encode())]
    with pytest.raises(ValueError):
        verify_package("Case01", files, digest("Case01", files))


def _case(root):
    source = root / "raw"
    source.mkdir()
    profile = root / "profile.json"
    profile.write_text(
        json.dumps(
            {
                "code": "Case01",
                "aliases": ["Участник 1"],
                "terms": ["Ромашка"],
                "shift": 10,
            }
        )
    )
    (source / "беседа матери Ивановой 2024-02-20.txt").write_text(
        "20240220_Визит\nАнна Иванова, 14.03.2025 10:15:00, Ромашка\nАД 118/76, F32.1",
        encoding="utf-8",
    )
    return source, profile, root / "private"


def test_file_date_not_taken_from_random_key(tmp_path, monkeypatch):
    source, profile, work = _case(tmp_path)
    keys = iter(["ac20240220bcefa2", "acdafffebbccefa2"])
    monkeypatch.setattr("app.deidentification.cli.secrets.token_hex", lambda _: next(keys))
    approve(work, prepare(source, profile, work))
    item = json.loads((work / "approved.deidentified.json").read_bytes())["files"][0]
    assert find_date(item["name"]).isoformat() == "2024-03-01"


def test_local_recognizer_two_passes(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Локальная обработка не должна обращаться в сеть")

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    pytest.importorskip("natasha")
    pytest.importorskip("presidio_analyzer")
    from app.deidentification.recognition import build_recognizer

    recognize = build_recognizer()
    assert recognize("Эсциталопрам, двадцать миллиграммов утром, с апреля.") == []
    assert recognize("Умеренно") == []
    assert recognize("Пол", header=True) == []
    assert recognize("контактная запись: новосибирске") == []
    assert set(recognize("Анна Иванова из Москвы работает в Яндексе")) == {
        "Анна Иванова",
        "Москвы",
        "Яндексе",
    }
    source, profile, work = _case(tmp_path)
    (source / "01.txt").write_text("контактная запись: новосибирске", encoding="utf-8")
    (source / "02.txt").write_text("Встреча в Новосибирске.", encoding="utf-8")
    with (Path(__file__).resolve().parents[2] / "content" / "instrument_items.csv").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        questions = [r["text"] for r in csv.DictReader(file)]
    with (source / "таблица.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["Имя", "Пол", *questions])
        writer.writerow(["Участник 1", "Ж", "Встреча в Москве."])
    token = prepare(source, profile, work, natasha=True)
    approve(work, token)
    package = json.loads((work / "approved.deidentified.json").read_bytes())
    texts = [f["text"] for f in package["files"]]
    assert "контактная запись: [скрыто]" in texts
    table = next(t for t in texts if t.startswith("Имя,"))
    assert next(csv.reader(io.StringIO(table))) == ["Имя", "Пол", *questions]
    assert "Москве" not in table


def test_recognizer_rechecks_approved_bytes(tmp_path, monkeypatch):
    source, profile, work = _case(tmp_path)
    monkeypatch.setattr("app.deidentification.cli._ner", lambda: lambda value: [])
    token = prepare(source, profile, work, natasha=True)
    monkeypatch.setattr(
        "app.deidentification.cli._ner",
        lambda: lambda value: ["остаток"] if "118/76" in value else [],
    )
    with pytest.raises(ValueError, match="распознанные"):
        approve(work, token)
    assert not (work / "approved.deidentified.json").exists()


def _pdf(path, second_page):
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        NumberObject,
    )

    writer = PdfWriter()
    for mode in ("text", second_page):
        page = writer.add_blank_page(width=200, height=200)
        if mode == "empty":
            continue
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        resources = page["/Resources"]
        resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
        content = DecodedStreamObject()
        commands = b"BT /F1 12 Tf 10 100 Td (Visit 20.02.2024 mail@example.org) Tj ET"
        if mode == "scan":
            image = DecodedStreamObject()
            image.update(
                {
                    NameObject("/Type"): NameObject("/XObject"),
                    NameObject("/Subtype"): NameObject("/Image"),
                    NameObject("/Width"): NumberObject(1),
                    NameObject("/Height"): NumberObject(1),
                    NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                    NameObject("/BitsPerComponent"): NumberObject(8),
                }
            )
            image.set_data(b"\xff")
            resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Scan"): writer._add_object(image)})
            commands += b"\nq 200 0 0 200 0 0 cm /Scan Do Q"
        content.set_data(commands)
        page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(path)


def test_pdf_pages(tmp_path):
    source, profile, work = _case(tmp_path)
    _pdf(source / "консультация.pdf", "text")
    approve(work, prepare(source, profile, work))
    package = json.loads((work / "approved.deidentified.json").read_bytes())
    text = next(f["text"] for f in package["files"] if f["name"].startswith("консультация"))
    assert text.count("Visit 01.03.2024 [скрыто]") == 2
    assert "example" not in text


@pytest.mark.parametrize("mode", ["empty", "scan"])
def test_incomplete_pdf_blocks_package(tmp_path, mode):
    source, profile, work = _case(tmp_path)
    _pdf(source / "консультация.pdf", mode)
    with pytest.raises(ValueError, match="слой"):
        prepare(source, profile, work)
    assert not (work / "review.txt").exists()


@pytest.mark.parametrize("ext", ["csv", "xlsx"])
def test_table_timestamps(tmp_path, ext):
    source, profile, work = _case(tmp_path)
    path = source / f"отметки.{ext}"
    rows = [["Отметка времени", "Имя"]]
    for value in (
        45678.5,
        "45678,5",
        datetime(2025, 1, 21, 12, 0, 0, 123000),
        "21/1/25 12:00",
    ):
        rows.append([value, "Участник 1"])
    if ext == "csv":
        with path.open("w", encoding="utf-8", newline="") as file:
            csv.writer(file).writerows(rows)
    else:
        book = Workbook()
        for row in rows:
            book.active.append(row)
        book.save(path)
    approve(work, prepare(source, profile, work))
    files = json.loads((work / "approved.deidentified.json").read_bytes())["files"]
    table = next(item["text"] for item in files if item["name"].endswith(".csv"))
    assert list(csv.reader(io.StringIO(table)))[1:] == [["31.01.2025 12:00:00", "Case01"]] * 4


def test_invalid_timestamp_blocks_preparation(tmp_path):
    source, profile, work = _case(tmp_path)
    (source / "опрос.csv").write_text("Отметка времени,Имя\n31.02.2024,Участник 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="дату заполнения"):
        prepare(source, profile, work)


def test_identifiers_and_citation():
    raw = (
        "ДЕМО-000123, 1985 года рождения. Анна Тестовна, была у Ивановой, John Smith, "
        "клиника «Лилия», 8 (900) 000-00-00, mail@example.org, пароль: abcde. "
        "20240220_Визит 20 февраля 2024. Жалобы на бессонницу."
    )
    masked = redact(raw, [], 10)
    for token in (
        "ДЕМО",
        "1985",
        "Анна",
        "Тестовна",
        "Ивановой",
        "John",
        "Лилия",
        "900",
        "example",
        "abcde",
    ):
        assert token not in masked
    assert "20240301_Визит 01.03.2024" in masked
    assert not scan(masked, [])
    assert original_span(raw, [], 10, masked.index("Жалобы"), len(masked)) == (
        raw.index("Жалобы"),
        len(raw),
    )
    assert original_span(raw, [], 10, 1, 3) is None


@pytest.mark.parametrize("ext", ["csv", "xlsx"])
def test_approved_table_and_document(tmp_path, ext):
    source, profile, work = _case(tmp_path)
    rows = [
        ["Отметка времени", "Имя", "Пол", "Свободный ответ"],
        ["14.03.2025 10:15:00", "Участник 1", "Ж", "пишет Анне mail@example.org"],
        ["15.03.2025 10:15:00", "Участник 2", "М", "чужие сведения"],
        ["15.03.2025 10:16:00", "", "М", "строка без имени"],
    ]
    path = source / f"Иванова.{ext}"
    if ext == "csv":
        with path.open("w", encoding="utf-8", newline="") as file:
            csv.writer(file).writerows(rows)
    else:
        book = Workbook()
        for row in rows:
            book.active.append(row)
        book.save(path)
    token = prepare(source, profile, work)
    assert not (work / "approved.deidentified.json").exists()
    with pytest.raises(ValueError):
        approve(work, "другой отчёт")
    approve(work, token)
    raw = (work / "approved.deidentified.json").read_text(encoding="utf-8")
    for word in (
        "Участник",
        "Иванов",
        "Анн",
        "Ромашка",
        "example",
        "чужие",
        "без имени",
        "shift",
        "aliases",
    ):
        assert word not in raw
    package = json.loads(raw)
    files = [(item["name"], item["text"].encode()) for item in package["files"]]
    verify_package("Case01", files, package["approval"])
    assert files[1][0].startswith("беседа родственника ") and files[1][0].endswith("2024-03-01.txt")
    assert "20240301_Визит" in files[1][1].decode()
    table = list(csv.reader(io.StringIO(files[0][1].decode())))
    assert table[0] == rows[0] and len(table) == 2
    assert table[1][:3] == ["24.03.2025 10:15:00", "Case01", "Ж"]


@pytest.mark.parametrize("change", ["nested", "text", "report", "review", "rename"])
def test_tampering(tmp_path, change):
    source, profile, work = _case(tmp_path)
    token = prepare(source, profile, work)
    path = next((work / "out").iterdir())
    if change == "nested":
        folder = work / "out" / "extra"
        folder.mkdir()
        (folder / "something.bin").write_bytes(b"hidden")
    elif change == "report":
        (work / "report.json").write_text("{}")
    elif change == "review":
        (work / "review.txt").write_text("changed")
    elif change == "rename":
        path.rename(path.with_name("original.txt"))
    else:
        path.write_text("changed")
    with pytest.raises(ValueError):
        approve(work, token)
    assert not (work / "approved.deidentified.json").exists()


def test_shift_pinned_and_anonymous_table_requires_confirmation(tmp_path):
    source, profile, work = _case(tmp_path)
    (source / "rows.csv").write_text("Ответ\nНет\n", encoding="utf-8")
    with pytest.raises(ValueError, match="подтверждение"):
        prepare(source, profile, work)
    profile.write_text(json.dumps(dict(json.loads(profile.read_bytes()), single_patient_tables=True, shift=5)))
    with pytest.raises(ValueError, match="сдвиг"):
        prepare(source, profile, tmp_path / "next")


@pytest.mark.parametrize(
    "value",
    ["Анна,Ответ\n1,нет", "Вопрос,Ответ\n1,mail@example.org", "Вопрос\nтокен: abc"],
)
def test_recheck_even_if_digest_matches(value):
    files = [("анкета 1234567890abcdef.csv", value.encode())]
    with pytest.raises(ValueError):
        verify_package("Case01", files, digest("Case01", files))


def test_cli_manual_confirmation(tmp_path):
    source, profile, work = _case(tmp_path)
    cmd = [sys.executable, "-m", "app.deidentification.cli"]
    cwd = Path(__file__).resolve().parents[1]
    subprocess.run(
        [*cmd, "prepare", source, profile, work],
        cwd=cwd,
        check=True,
        capture_output=True,
    )
    token = (work / "review.txt").read_text(encoding="utf-8").splitlines()[-1]
    subprocess.run(
        [*cmd, "approve", work],
        cwd=cwd,
        input=token.encode() + b"\n",
        check=True,
        capture_output=True,
    )
    assert json.loads((work / "approved.deidentified.json").read_bytes())["approval"] == token
