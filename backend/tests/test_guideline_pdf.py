"""Проверки разбора PDF на вымышленных рекомендациях."""

from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.hypotheses.import_guidelines import Guideline
from app.hypotheses.pdf import parse_pdf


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
