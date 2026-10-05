from __future__ import annotations

import io
import zipfile

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from lxml import etree

from app.documents.word import W_NS, OpenXmlTemplateRenderer

NS = {"w": W_NS}
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def save(document) -> bytes:
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def xml_part(data: bytes, name="word/document.xml"):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return etree.fromstring(archive.read(name))


def paragraph_text(paragraph) -> str:
    return "".join("\n" if node.tag == qn("w:br") else node.text or ""
                   for node in paragraph.iter() if node.tag in {qn("w:t"), qn("w:br")})


def make_template(selector: str) -> bytes:
    document = Document()
    document.sections[0].header.paragraphs[0].text = "En-tête conservé"
    paragraph = document.add_paragraph()
    paragraph.add_run("Avant ")
    run = paragraph.add_run("{{corps}}")
    run.font.name = "Arial"
    run.font.size = Pt(11)
    run.bold = True
    run.italic = True
    paragraph.add_run(" Après")
    if selector == "tag:corps":
        control = OxmlElement("w:sdt")
        properties = OxmlElement("w:sdtPr")
        tag = OxmlElement("w:tag")
        tag.set(qn("w:val"), "corps")
        properties.append(tag)
        content = OxmlElement("w:sdtContent")
        run._r.addprevious(control)
        control.extend([properties, content])
        content.append(run._r)
    elif selector == "bookmark:corps":
        start = OxmlElement("w:bookmarkStart")
        start.set(qn("w:id"), "7")
        start.set(qn("w:name"), "corps")
        end = OxmlElement("w:bookmarkEnd")
        end.set(qn("w:id"), "7")
        run._r.addprevious(start)
        run._r.addnext(end)
    return save(document)


@pytest.mark.parametrize("selector", ["{{corps}}", "tag:corps", "bookmark:corps"])
def test_multiline_replacements_use_word_breaks_and_keep_styles_and_paragraphs(selector) -> None:
    original = make_template(selector)
    value = "Madame,\r\n\r\n Première ligne. \nDeuxième ligne.\rFin.\n"
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    rendered = OpenXmlTemplateRenderer().render(original, {selector: value})
    before = xml_part(original)
    after = xml_part(rendered)
    paragraphs = after.xpath(".//w:body/w:p", namespaces=NS)
    assert len(paragraphs) == len(before.xpath(".//w:body/w:p", namespaces=NS)) == 1
    assert paragraph_text(paragraphs[0]) == f"Avant {normalized} Après"
    assert len(after.xpath(".//w:br", namespaces=NS)) == normalized.count("\n")
    assert not any("\n" in (node.text or "") or "\r" in (node.text or "")
                   for node in after.xpath(".//w:t", namespaces=NS))
    runs = after.xpath(".//w:r[w:rPr/w:b]", namespaces=NS)
    assert len(runs) == 1
    assert runs[0].xpath("./w:rPr/w:rFonts/@w:ascii", namespaces=NS) == ["Arial"]
    assert runs[0].xpath("./w:rPr/w:sz/@w:val", namespaces=NS) == ["22"]
    assert runs[0].xpath("./w:rPr/w:i", namespaces=NS)
    assert len(runs[0].xpath("./w:br", namespaces=NS)) == normalized.count("\n")
    assert all(node.get(XML_SPACE) == "preserve" for node in runs[0].xpath("./w:t", namespaces=NS))
    with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(io.BytesIO(rendered)) as target:
        assert source.namelist() == target.namelist()
        for name in source.namelist():
            if name != "word/document.xml":
                assert source.read(name) == target.read(name), name


def test_line_break_conversion_happens_after_all_field_replacements() -> None:
    document = Document()
    document.add_paragraph("{{premier}}")
    rendered = OpenXmlTemplateRenderer().render(save(document), {
        "{{premier}}": "Ligne 1\n{{second}}", "{{second}}": "Ligne 2\nLigne 3",
    })
    assert Document(io.BytesIO(rendered)).paragraphs[0].text == "Ligne 1\nLigne 2\nLigne 3"


def test_parts_without_replacements_remain_byte_identical() -> None:
    document = Document()
    document.add_paragraph("Texte existant\nDeuxième ligne")
    original = save(document)
    rendered = OpenXmlTemplateRenderer().render(original, {})
    with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(io.BytesIO(rendered)) as target:
        for name in source.namelist():
            assert source.read(name) == target.read(name), name
