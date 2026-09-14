from __future__ import annotations

import io
import os
import zipfile

import pytest
from docx import Document

from app.documents import (
    DocxExtractor,
    OpenXmlTemplateRenderer,
    UnsafeDocumentError,
    WordPdfExporter,
    validate_document,
)


def make_docx(text: str) -> bytes:
    document = Document()
    document.add_heading("Note juridique", level=1)
    document.add_paragraph(text)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def test_docx_template_replacement_preserves_package() -> None:
    original = make_docx("Objet : {{objet}}\n\n{{corps}}")
    renderer = OpenXmlTemplateRenderer()
    rendered = renderer.render(original, {"{{objet}}": "Discipline", "{{corps}}": "Analyse"})
    extracted = DocxExtractor().extract(rendered, "note.docx")
    assert "Discipline" in extracted
    assert "Analyse" in extracted
    with zipfile.ZipFile(io.BytesIO(rendered)) as archive:
        assert "word/styles.xml" in archive.namelist()


def test_marker_split_across_runs_is_replaced_without_losing_surrounding_text() -> None:
    document = Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("Objet : {{ob")
    styled = paragraph.add_run("jet}}")
    styled.bold = True
    paragraph.add_run(" — fin")
    output = io.BytesIO()
    document.save(output)
    rendered = OpenXmlTemplateRenderer().render(output.getvalue(), {"{{objet}}": "Discipline"})
    result = Document(io.BytesIO(rendered))
    assert result.paragraphs[0].text == "Objet : Discipline — fin"


def test_missing_template_target_is_rejected() -> None:
    with pytest.raises(ValueError, match="Zones absentes"):
        OpenXmlTemplateRenderer().render(make_docx("Texte"), {"tag:absent": "Valeur"})


def test_macro_enabled_office_file_is_rejected() -> None:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", "types")
        archive.writestr("word/document.xml", "<document />")
        archive.writestr("word/vbaProject.bin", b"macro")
    with pytest.raises(UnsafeDocumentError):
        validate_document(output.getvalue(), "modele.docx", 10_000_000)


def test_office_extension_must_match_package_contents() -> None:
    original = make_docx("Texte")
    with pytest.raises(UnsafeDocumentError, match="extension Office"):
        validate_document(original, "tableau.xlsx", 10_000_000)


def test_pdf_zip_polyglot_is_rejected() -> None:
    output = io.BytesIO(b"%PDF-1.7\n%%EOF\n")
    with zipfile.ZipFile(output, "a") as archive:
        archive.writestr("payload.txt", "contenu")
    with pytest.raises(UnsafeDocumentError, match="polyglotte"):
        validate_document(output.getvalue(), "piece.pdf", 10_000_000, "application/pdf")


def test_mime_type_must_match_extension() -> None:
    with pytest.raises(UnsafeDocumentError, match="MIME"):
        validate_document(make_docx("Texte"), "piece.docx", 10_000_000, "application/pdf")


@pytest.mark.skipif(os.environ.get("LEGAL_TEST_WORD") != "1", reason="test Word explicite")
def test_real_word_pdf_export(tmp_path) -> None:  # type: ignore[no-untyped-def]
    pdf = WordPdfExporter().export(make_docx("Export PDF réel"), tmp_path, timeout_seconds=60)
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 1000
