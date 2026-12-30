"""Проверка декоративного разделителя и неполного чтения DOCX на синтетических файлах."""

import io
import zipfile

import pytest

from app.ingest.readers import ReadError, read_docx

_DOCUMENT = """<w:document
 xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
 xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
 xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"
 xmlns:v="urn:schemas-microsoft-com:vml"
 xmlns:o="urn:schemas-microsoft-com:office:office"
 xmlns:wp14="http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <w:body><w:p><w:r><w:t>До</w:t><w:tab/><w:t>разделителя</w:t></w:r></w:p>
 {}
 <w:p><w:r><w:t>После</w:t><w:br/><w:t>строки</w:t></w:r></w:p></w:body>
</w:document>"""

_SEPARATOR = """<w:p><w:pPr/><w:r><mc:AlternateContent>
 <mc:Choice Requires="wps"><w:drawing><wp:inline distT="0">
  <wp:extent cx="3810000" cy="12700"/><wp:docPr id="1" name="Разделитель"/>
  <a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
   <wps:wsp><wps:cNvSpPr/><wps:spPr>
    <a:xfrm><a:off x="0" y="0"/><a:ext cx="3810000" cy="12700"/></a:xfrm>
    <a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
    <a:solidFill><a:srgbClr val="888888"/></a:solidFill><a:ln w="0"><a:noFill/></a:ln>
   </wps:spPr><wps:bodyPr/></wps:wsp>
  </a:graphicData></a:graphic>
 </wp:inline></w:drawing></mc:Choice>
 <mc:Fallback><w:pict><v:rect id="s1" stroked="f"
 style="position:absolute;margin-left:0pt;margin-top:-1.1pt;width:300pt;height:1pt">
 <v:fill type="solid"/></v:rect></w:pict></mc:Fallback>
</mc:AlternateContent></w:r></w:p>"""


def _docx(body, extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", _DOCUMENT.format(body))
        if extra:
            archive.writestr(extra, b"synthetic")
    return buffer.getvalue()


def test_plain_paragraphs_and_separator_keep_text_boundaries():
    assert read_docx(_docx("")) == "До\tразделителя\nПосле\nстроки"
    assert read_docx(_docx(_SEPARATOR * 2)) == "До\tразделителя\n\n\nПосле\nстроки"


def test_rounded_vml_copy_with_office_properties():
    line = (
        _SEPARATOR.replace("width:300pt", "width:300.05pt")
        .replace("<v:fill ", '<v:fill o:detectmouseclick="f" ')
        .replace("<v:rect ", '<v:rect path="m0,0l-300,0l-300,-1l0,-1xe" ')
        .replace(
            "</wp:inline>",
            '<wp14:sizeRelH relativeFrom="page"><wp14:pctWidth>'
            "100000</wp14:pctWidth></wp14:sizeRelH></wp:inline>",
        )
    )
    assert read_docx(_docx(line)) == "До\tразделителя\n\nПосле\nстроки"


@pytest.mark.parametrize(
    "before,after",
    [
        ("wp:inline", "wp:anchor"),
        ('prst="rect"', 'prst="ellipse"'),
        ('cy="12700"', 'cy="3810000"'),
        ('y="0"', 'y="-123"'),
        ("<a:xfrm>", '<a:xfrm rot="5400000">'),
        ("<wps:bodyPr/>", "<wps:txbx><w:txbxContent/></wps:txbx>"),
        ("<wps:bodyPr/>", '<a:blip r:embed="rId1"/>'),
        ("<wps:bodyPr/>", "<w:t>Скрытая надпись</w:t>"),
        ("<v:fill", '<v:fill src="https://invalid.example/"'),
        ("<v:rect ", '<v:rect r:id="rId1" '),
        ("</v:rect>", "<v:imagedata/></v:rect>"),
        ("height:1pt", "height:200pt"),
        ("margin-top:-1.1pt", "margin-top:-125pt"),
        ("<v:rect ", '<v:rect path="m0,0l50,50xe" '),
        ("<wp:docPr ", '<wp:docPr descr="Текст" '),
        ("</w:r>", "<w:t>Обычный текст</w:t></w:r>"),
        ("</mc:Choice>", "<w:drawing/></mc:Choice>"),
    ],
)
def test_nonempty_or_unverified_shape_blocks_entire_document(before, after):
    assert before in _SEPARATOR
    with pytest.raises(ReadError, match="изображения"):
        read_docx(_docx(_SEPARATOR + _SEPARATOR.replace(before, after)))


@pytest.mark.parametrize("extra", ["word/media/image.png", "word/embeddings/file.bin"])
def test_embedded_payload_is_not_a_separator(extra):
    with pytest.raises(ReadError, match="изображения"):
        read_docx(_docx(_SEPARATOR, extra))


@pytest.mark.parametrize("tag", ["drawing", "object", "altChunk", "pict"])
def test_unpaired_object_is_never_skipped(tag):
    with pytest.raises(ReadError, match="изображения"):
        read_docx(_docx(_SEPARATOR + f"<w:p><w:r><w:{tag}/></w:r></w:p>"))
