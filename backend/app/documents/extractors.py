from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from lxml import etree

from app.providers.interfaces import DocumentExtractor

ALLOWED_SUFFIXES = {".pdf", ".docx", ".txt", ".xlsx", ".pptx"}
OFFICE_SUFFIXES = {".docx", ".xlsx", ".pptx"}
MACRO_PARTS = {"vbaProject.bin", "vbaData.xml"}
OFFICE_REQUIRED_PARTS = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}
EXPECTED_MIME_TYPES = {
    ".pdf": {"application/pdf"},
    ".txt": {"text/plain"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
    ".xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
    ".pptx": {"application/vnd.openxmlformats-officedocument.presentationml.presentation"},
}


class UnsafeDocumentError(ValueError):
    pass


def validate_document(
    data: bytes, filename: str, max_bytes: int, content_type: str | None = None
) -> str:
    suffix = Path(filename).suffix.casefold()
    if suffix not in ALLOWED_SUFFIXES:
        raise UnsafeDocumentError("Format non autorisé")
    if not data:
        raise UnsafeDocumentError("Fichier vide")
    if len(data) > max_bytes:
        raise UnsafeDocumentError("Fichier trop volumineux")
    supplied_type = (content_type or "").split(";", 1)[0].strip().casefold()
    if supplied_type and supplied_type != "application/octet-stream":
        if supplied_type not in EXPECTED_MIME_TYPES[suffix]:
            raise UnsafeDocumentError("Le type MIME ne correspond pas à l’extension")
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-4096:]:
            raise UnsafeDocumentError("Signature PDF invalide")
        if zipfile.is_zipfile(io.BytesIO(data)):
            raise UnsafeDocumentError("Fichier PDF polyglotte interdit")
    if suffix in OFFICE_SUFFIXES:
        if not data.startswith(b"PK"):
            raise UnsafeDocumentError("Signature Office Open XML invalide")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
                if len(names) > 10_000:
                    raise UnsafeDocumentError("Archive Office anormalement complexe")
                expanded = sum(item.file_size for item in archive.infolist())
                if expanded > min(max_bytes * 20, 500_000_000):
                    raise UnsafeDocumentError("Archive Office décompressée trop volumineuse")
                if expanded > max(len(data) * 100, 10_000_000):
                    raise UnsafeDocumentError("Taux de compression Office anormal")
                lower_names = {name.casefold() for name in names}
                if "[content_types].xml" not in lower_names:
                    raise UnsafeDocumentError("Package Office Open XML incomplet")
                if OFFICE_REQUIRED_PARTS[suffix].casefold() not in lower_names:
                    raise UnsafeDocumentError("Le contenu ne correspond pas à l’extension Office")
                if any(
                    any(part.casefold() in name for part in MACRO_PARTS) for name in lower_names
                ):
                    raise UnsafeDocumentError("Les documents contenant des macros sont interdits")
        except zipfile.BadZipFile as exc:
            raise UnsafeDocumentError("Archive Office corrompue") from exc
    if suffix == ".txt" and b"\x00" in data[:4096]:
        raise UnsafeDocumentError("Le fichier texte semble binaire")
    return suffix


class TextExtractor(DocumentExtractor):
    def supports(self, filename: str, content_type: str | None) -> bool:
        return Path(filename).suffix.casefold() == ".txt"

    def extract(self, data: bytes, filename: str) -> str:
        for encoding in ("utf-8-sig", "utf-8", "cp1252"):
            try:
                return data.decode(encoding).strip()
            except UnicodeDecodeError:
                continue
        raise ValueError("Encodage texte non reconnu")


class DocxExtractor(DocumentExtractor):
    word_namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    def supports(self, filename: str, content_type: str | None) -> bool:
        return Path(filename).suffix.casefold() == ".docx"

    def extract(self, data: bytes, filename: str) -> str:
        paragraphs: list[str] = []
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [
                name
                for name in archive.namelist()
                if name == "word/document.xml"
                or re.fullmatch(r"word/(header|footer)\d+\.xml", name)
                or name in {"word/footnotes.xml", "word/endnotes.xml"}
            ]
            for name in names:
                parser = etree.XMLParser(
                    resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
                )
                root = etree.fromstring(archive.read(name), parser=parser)
                for paragraph in root.xpath(".//w:p", namespaces={"w": self.word_namespace}):
                    text = "".join(
                        node.text or ""
                        for node in paragraph.xpath(".//w:t", namespaces={"w": self.word_namespace})
                    ).strip()
                    if text:
                        paragraphs.append(text)
        return "\n\n".join(paragraphs)


class PdfExtractor(DocumentExtractor):
    def supports(self, filename: str, content_type: str | None) -> bool:
        return Path(filename).suffix.casefold() == ".pdf"

    def extract(self, data: bytes, filename: str) -> str:
        try:
            import fitz
        except ImportError as exc:
            raise RuntimeError("Installez l'option documents pour lire les PDF") from exc
        with fitz.open(stream=data, filetype="pdf") as document:
            pages = [page.get_text("text", sort=True).strip() for page in document]
        text = "\n\n".join(page for page in pages if page)
        if not text:
            raise ValueError("PDF sans couche texte ; activez l'OCR pour ce document")
        return text


class XlsxExtractor(DocumentExtractor):
    def supports(self, filename: str, content_type: str | None) -> bool:
        return Path(filename).suffix.casefold() == ".xlsx"

    def extract(self, data: bytes, filename: str) -> str:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError("Installez l'option documents pour lire les XLSX") from exc
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        output: list[str] = []
        for sheet in workbook.worksheets:
            output.append(f"# Feuille : {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                values = ["" if value is None else str(value) for value in row]
                if any(values):
                    output.append(" | ".join(values))
        workbook.close()
        return "\n".join(output)


class PptxExtractor(DocumentExtractor):
    def supports(self, filename: str, content_type: str | None) -> bool:
        return Path(filename).suffix.casefold() == ".pptx"

    def extract(self, data: bytes, filename: str) -> str:
        try:
            from pptx import Presentation
        except ImportError as exc:
            raise RuntimeError("Installez l'option documents pour lire les PPTX") from exc
        presentation = Presentation(io.BytesIO(data))
        output: list[str] = []
        for index, slide in enumerate(presentation.slides, start=1):
            output.append(f"# Diapositive {index}")
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    output.append(shape.text.strip())
        return "\n".join(output)


class ExtractorRegistry:
    def __init__(self) -> None:
        self.extractors: list[DocumentExtractor] = [
            TextExtractor(),
            DocxExtractor(),
            PdfExtractor(),
            XlsxExtractor(),
            PptxExtractor(),
        ]

    def extract(self, data: bytes, filename: str, content_type: str | None = None) -> str:
        for extractor in self.extractors:
            if extractor.supports(filename, content_type):
                return extractor.extract(data, filename)
        raise ValueError("Aucun extracteur disponible pour ce format")
