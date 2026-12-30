"""Проверки разбора PDF на вымышленных рекомендациях."""

from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.hypotheses.import_guidelines import Guideline
from app.hypotheses.pdf import inspect_pdf, parse_pdf


def _pdf(*pages: str) -> bytes:
    """Создать текстовый PDF с двухбайтной кодировкой без файлов на диске."""
    pdf = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type0"),
            NameObject("/BaseFont"): NameObject("/Test"),
            NameObject("/Encoding"): NameObject("/Identity-H"),
        }
    )
    for text in pages:
        page = pdf.add_blank_page(600, 800)
        if not text:
            continue
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject({NameObject("/F"): font}),
            }
        )
        stream = DecodedStreamObject()
        lines = "".join(f"<{line.encode('utf-16-be').hex()}> Tj T* " for line in text.splitlines())
        stream.set_data(f"BT /F 10 Tf 12 TL 15 780 Td {lines} ET".encode())
        page[NameObject("/Contents")] = stream
    result = BytesIO()
    pdf.write(result)
    return result.getvalue()


def _parse(data: bytes):
    return parse_pdf(data, "KR123", "Проверка примера", "Редакция эксперта")


def test_read_pages_and_notes():
    data = _pdf(
        "1.1 Первый раздел\nРекомендуется сверить\nпервую запись.\n1",
        "Уровень убедительности рекомендаций – В\n(уровень достоверности доказательств 3).\n"
        "Комментарий: Первая строка\nи вторая.\n2. Раздел проверки\n"
        "• Следующий пункт. УУР A, УДД 2.\nСписок литературы\n1. Текст источника",
    )
    doc = Guideline.model_validate(_parse(data))
    assert (doc.id, doc.source_file, doc.pages, doc.version) == ("KR123", "KR123.pdf", 2, "Редакция эксперта")
    a, b = doc.items
    assert (a.id, a.page, a.section_no, a.section, a.uur, a.udd) == ("K001", 1, "1.1", "Первый раздел", "B", 3)
    assert a.text == "Рекомендуется сверить первую запись."
    assert a.comment == "Первая строка и вторая."
    assert (b.id, b.page, b.section_no, b.uur, b.udd) == ("K002", 2, "2", "A", 2)
    assert b.text == "• Следующий пункт." and not b.comment


def test_contents_and_section_boundaries():
    data = _pdf(
        "Оглавление\n1. Название .... 2\nСписок литературы .... 3",
        "1. Название\n1) Не рекомендовано пропускать строки. УУР С (УДД 5)\n"
        "Комментарий: Важна последовательность.",
    )
    (item,) = _parse(data)["items"]
    assert item["page"] == 2 and item["uur"] == "C" and item["section"] == "Название"
    assert item["comment"] == "Важна последовательность."


@pytest.mark.parametrize(
    "text",
    [
        "",
        "1. Раздел\nВводная часть.",
        "Рекомендуется проверить запись. УУР А (УДД 2)",
        "1. Раздел\nУУР B (УДД 2)",
        "1. Раздел\nРекомендуется проверить запись. УУР А (УДД 6)",
        "1. Раздел\n• Первый пункт\n• Второй пункт\nУУР С (УДД 3)",
        "1. Раздел\n• Первый пункт • Второй пункт\nУУР С (УДД 3)",
        "1. Раздел\n• Пункт. УУР С (УДД 3)\n2. Заголовок\nКомментарий: Из другого раздела.",
        "1. Раздел\n• Пункт. УУР С (УДД 3)\nУУР А (УДД 2)",
        "1. Раздел\n• Пункт. УУР С (УДД 3)\n• Другой пункт без уровней.",
    ],
)
def test_no_guesses(text):
    with pytest.raises(ValueError):
        _parse(_pdf(text))


def test_corrupt_or_scan():
    for data in (b"", b"%PDF-1.6\ninvalid", _pdf("1. Раздел\n• Пункт. УУР С (УДД 3)", "")):
        with pytest.raises(ValueError, match="PDF"):
            _parse(data)


def test_embedded_point_and_cross_page_labels():
    doc = _parse(_pdf(
        "2.3. Общие правила,\nвключая проверку источника\n"
        "1. Рекомендуется определить начало. УУР: А; УДД: 2.\n"
        "Комментарии: Сохранить первое пояснение. Для повторного визита рекомендуется\n"
        "сверить сведения. Уровень убедительности рекомендаций (УУР) — В",
        "2\n(уровень достоверности рекомендации — 3).\n"
        "Комментарий: Ещё одно пояснение.\n• Проверить результат. УДД 1, УУР C.",
    ))
    a, b, c = doc["items"]
    assert a["section"] == "Общие правила, включая проверку источника"
    assert a["text"] == "1. Рекомендуется определить начало."
    assert a["comment"] == "Сохранить первое пояснение."
    assert b["text"] == "Для повторного визита рекомендуется сверить сведения."
    assert (b["uur"], b["udd"], b["page"]) == ("B", 3, 1)
    assert b["comment"] == "Ещё одно пояснение."
    assert (c["uur"], c["udd"], c["page"], c["section_no"]) == ("C", 1, 2, "2.3")


def test_embedded_reference_is_not_a_new_point_and_separate_grades_continue_the_list():
    doc = _parse(_pdf(
        "2. Раздел\n• Рекомендуются два варианта:\n− первый [1]; УУР В, УДД 3.\n"
        "Комментарий: В описании упомянута публикация (УУР-С; УДД-5): пример.\n"
        "− или второй [2]. УУР А, УДД 2.\n"
        "3. Новый раздел\n• Самостоятельный пункт. УУР B, УДД 4.",
    ))
    first, second, third = doc["items"]
    assert first["text"] == "• Рекомендуются два варианта: − первый [1];"
    assert first["comment"].endswith("(УУР-С; УДД-5): пример.")
    assert second["continues"] == first["id"] and second["text"] == "− или второй [2]."
    assert "continues" not in third and third["section_no"] == "3"


def test_unreadable_sheet_does_not_join_sources_or_shift_page_numbers():
    data = _pdf(
        "1. Начало\n• Рекомендуется сверить источник. УУР A, УДД 1.\n• Пункт оборван",
        "",
        "продолжение после скана. УУР B, УДД 2.\n2. После пропуска\n• Ещё один пункт. УУР С (УДД 5).",
    )
    count, items, issues = inspect_pdf(data)
    assert count == 3 and [i["page"] for i in items] == [1, 3]
    assert any(i["page"] == 2 and i["reason"] == "unreadable" for i in issues)
    assert all("после скана" not in i["text"] for i in items)
    with pytest.raises(ValueError):
        _parse(data)


def test_missing_grade_never_uses_next_heading_or_loses_next_point():
    data = _pdf(
        "3. Раздел\n• Первый пункт. УУР С (УДД 4).\nКомментарий: Уточнение.",
        "• Следующий пункт без оценки.\nУровень убедительности рекомендации — B "
        "(уровень достоверности доказательств\n3.1.1 Следующая тема\n• Новый пункт. УУР С, УДД 3.",
    )
    _, (first, missing, last), issues = inspect_pdf(data)
    assert first["comment"] == "Уточнение." and last["section_no"] == "3.1.1"
    assert last["text"] == "• Новый пункт."
    assert not issues and missing["page"] == 2 and "пункт без оценки" in missing["text"]
    assert (missing["uur"], missing["udd"]) == ("B", "not_stated")


def test_list_inside_comment_does_not_replace_following_recommendation():
    doc = _parse(_pdf(
        "2. Раздел\n• Один пункт. УУР В (УДД 1).\nКомментарий: Примеры:\n"
        "• первый;\n• второй.\nДля следующей записи\nрекомендуется проверить дату [1]. УУР С (УДД 3)."
    ))
    a, b = doc["items"]
    assert a["comment"] == "Примеры: • первый; • второй."
    assert b["text"] == "Для следующей записи рекомендуется проверить дату [1]."


def test_hyphenated_labels_and_incomplete_next_point_inside_comment():
    data = _pdf(
        "1. Раздел\nРекомен-\nдуется сравнить запись.\nУровень убеди-\nтельности рекомендаций А "
        "(уровень досто-\nверности доказательств 4).\nКомментарий: Пояснение.\n"
        "• Следующий пункт без подписи."
    )
    _, (first,), (warning,) = inspect_pdf(data)
    assert first["text"] == "Рекомендуется сравнить запись." and first["comment"] == "Пояснение."
    assert warning["reason"] == "missing" and warning["quote"].startswith("• Следующий")
    with pytest.raises(ValueError):
        _parse(data)


@pytest.mark.parametrize("heading", ["2. Следующая тема", "2.1 Следующая тема"])
def test_heading_number_is_not_a_grade(heading):
    data = _pdf(f"1. Тема\n• Пропуск. УУР A, УДД\n{heading}\n• Новый пункт. УУР В, УДД 2.")
    _, (item,), problems = inspect_pdf(data)
    assert item["text"] == "• Новый пункт." and item["section"] == "Следующая тема"
    assert problems[0]["reason"] == "metadata"
