from __future__ import annotations

import io
import multiprocessing
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

from app.config import Settings, get_settings
from app.providers.interfaces import TemplateRenderer

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_PARTS = {
    "word/document.xml",
    "word/footnotes.xml",
    "word/endnotes.xml",
}


class OpenXmlTemplateRenderer(TemplateRenderer):
    def render(self, template: bytes, fields: dict[str, str]) -> bytes:
        source = io.BytesIO(template)
        target = io.BytesIO()
        replacements = {selector: 0 for selector in fields}
        with (
            zipfile.ZipFile(source) as archive,
            zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as output,
        ):
            for info in archive.infolist():
                payload = archive.read(info.filename)
                if self._is_text_part(info.filename):
                    payload, counts = self._replace_part(payload, fields)
                    for selector, count in counts.items():
                        replacements[selector] += count
                output.writestr(info, payload)
        missing = [selector for selector, count in replacements.items() if count == 0]
        if missing:
            raise ValueError("Zones absentes du canevas : " + ", ".join(sorted(missing)))
        return target.getvalue()

    def _is_text_part(self, name: str) -> bool:
        return name in XML_PARTS or name.startswith("word/header") or name.startswith("word/footer")

    def _replace_part(self, payload: bytes, fields: dict[str, str]) -> tuple[bytes, dict[str, int]]:
        parser = etree.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
        )
        root = etree.fromstring(payload, parser=parser)
        counts: dict[str, int] = {}
        for selector, value in fields.items():
            if selector.startswith("tag:"):
                counts[selector] = self._replace_content_controls(root, selector[4:], value)
            elif selector.startswith("bookmark:"):
                counts[selector] = self._replace_bookmarks(root, selector[9:], value)
            else:
                counts[selector] = self._replace_markers(root, selector, value)
        if not any(counts.values()):
            return payload, counts
        self._materialize_line_breaks(root)
        return (
            etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True),
            counts,
        )

    def _materialize_line_breaks(self, root: etree._Element) -> None:
        """Word attend w:br : un LF littéral dans w:t devient un espace.

        Chaque ligne reste dans le même run, avec sa police et ses propriétés.
        Les lignes vides deviennent des sauts consécutifs ; aucun paragraphe
        existant du canevas n'est créé, fusionné ou supprimé.
        """
        space_attribute = "{http://www.w3.org/XML/1998/namespace}space"
        for node in root.xpath(".//w:t", namespaces={"w": W_NS}):
            content = (node.text or "").replace("\r\n", "\n").replace("\r", "\n")
            if "\n" not in content:
                continue
            parent = node.getparent()
            if parent is None:
                continue
            lines = content.split("\n")
            attributes = dict(node.attrib)
            attributes[space_attribute] = "preserve"
            tail = node.tail
            node.text = lines[0]
            node.set(space_attribute, "preserve")
            node.tail = None
            position = parent.index(node) + 1
            last = node
            for line in lines[1:]:
                parent.insert(position, etree.Element(f"{{{W_NS}}}br"))
                following = etree.Element(f"{{{W_NS}}}t", attrib=attributes)
                following.text = line
                parent.insert(position + 1, following)
                position += 2
                last = following
            last.tail = tail

    def _replace_markers(self, root: etree._Element, marker: str, value: str) -> int:
        if not marker:
            raise ValueError("Un marqueur de canevas ne peut pas être vide")
        count = 0
        for paragraph in root.xpath(".//w:p", namespaces={"w": W_NS}):
            while True:
                nodes = paragraph.xpath(".//w:t", namespaces={"w": W_NS})
                combined = "".join(node.text or "" for node in nodes)
                start = combined.find(marker)
                if start < 0:
                    break
                end = start + len(marker)
                cursor = 0
                start_index = end_index = -1
                start_offset = end_offset = 0
                for index, node in enumerate(nodes):
                    node_text = node.text or ""
                    next_cursor = cursor + len(node_text)
                    if start_index < 0 and start < next_cursor:
                        start_index = index
                        start_offset = start - cursor
                    if end_index < 0 and end <= next_cursor:
                        end_index = index
                        end_offset = end - cursor
                        break
                    cursor = next_cursor
                if start_index < 0 or end_index < 0:
                    break
                prefix = (nodes[start_index].text or "")[:start_offset]
                suffix = (nodes[end_index].text or "")[end_offset:]
                nodes[start_index].text = (
                    prefix + value + (suffix if start_index == end_index else "")
                )
                for index in range(start_index + 1, end_index):
                    nodes[index].text = ""
                if end_index != start_index:
                    nodes[end_index].text = suffix
                count += 1
        return count

    def _replace_content_controls(self, root: etree._Element, tag: str, value: str) -> int:
        count = 0
        for control in root.xpath(".//w:sdt", namespaces={"w": W_NS}):
            tags = control.xpath("./w:sdtPr/w:tag", namespaces={"w": W_NS})
            if not tags or tags[0].get(f"{{{W_NS}}}val") != tag:
                continue
            nodes = control.xpath("./w:sdtContent//w:t", namespaces={"w": W_NS})
            if nodes:
                self._replace_text_nodes(nodes, value)
                count += 1
        return count

    def _replace_bookmarks(self, root: etree._Element, name: str, value: str) -> int:
        start_tag = f"{{{W_NS}}}bookmarkStart"
        end_tag = f"{{{W_NS}}}bookmarkEnd"
        text_tag = f"{{{W_NS}}}t"
        count = 0
        active_id: str | None = None
        nodes: list[etree._Element] = []
        for node in root.iter():
            if node.tag == start_tag and node.get(f"{{{W_NS}}}name") == name:
                active_id = node.get(f"{{{W_NS}}}id")
                nodes = []
            elif active_id is not None and node.tag == text_tag:
                nodes.append(node)
            elif (
                active_id is not None
                and node.tag == end_tag
                and node.get(f"{{{W_NS}}}id") == active_id
            ):
                if nodes:
                    self._replace_text_nodes(nodes, value)
                    count += 1
                active_id = None
                nodes = []
        return count

    def _replace_text_nodes(self, nodes: list[etree._Element], value: str) -> None:
        nodes[0].text = value
        for node in nodes[1:]:
            node.text = ""


class LibreOfficePdfExporter:
    """Export Linux avec un profil temporaire propre à chaque conversion."""

    def __init__(self, executable: str = "soffice") -> None:
        self.executable = executable

    def export(self, docx: bytes, working_dir: Path, timeout_seconds: int = 110) -> bytes:
        executable = shutil.which(self.executable)
        if not executable:
            raise RuntimeError("LibreOffice n'est pas disponible pour l'export PDF")
        working_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="libreoffice-job-", dir=working_dir) as temp:
            temp_dir = Path(temp).resolve()
            source = temp_dir / "source.docx"
            source.write_bytes(docx)
            try:
                result = subprocess.run(
                    [
                        executable,
                        f"-env:UserInstallation={(temp_dir / 'profile').as_uri()}",
                        "--headless",
                        "--nologo",
                        "--nodefault",
                        "--norestore",
                        "--convert-to",
                        "pdf:writer_pdf_Export",
                        "--outdir",
                        str(temp_dir),
                        str(source),
                    ],
                    capture_output=True,
                    timeout=timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError("L'export PDF LibreOffice a dépassé le délai maximal") from exc
            target = temp_dir / "source.pdf"
            if result.returncode != 0 or not target.is_file():
                raise RuntimeError("LibreOffice n'a produit aucun PDF")
            pdf = target.read_bytes()
            if not pdf.startswith(b"%PDF-"):
                raise RuntimeError("Le PDF produit par LibreOffice est invalide")
            return pdf


def build_pdf_exporter(settings: Settings | None = None):  # type: ignore[no-untyped-def]
    settings = settings or get_settings()
    provider = settings.pdf_exporter
    if provider == "auto":
        provider = "word" if os.name == "nt" else "libreoffice"
    if provider == "word":
        return WordPdfExporter()
    return LibreOfficePdfExporter(settings.libreoffice_executable)


class WordPdfExporter:
    """Conversion via une instance Word dédiée à l'appel courant.

    Ce composant doit tourner dans une session Windows interactive. Il ne tue
    jamais une instance Word qui n'a pas été créée par DispatchEx.
    """

    def export(self, docx: bytes, working_dir: Path, timeout_seconds: int = 110) -> bytes:
        working_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="word-job-", dir=working_dir) as temp:
            temp_dir = Path(temp)
            docx_path = temp_dir / "source.docx"
            pdf_path = temp_dir / "result.pdf"
            pid_path = temp_dir / "word.pid"
            error_path = temp_dir / "error.txt"
            docx_path.write_bytes(docx)
            process = multiprocessing.get_context("spawn").Process(
                target=_word_export_worker,
                args=(docx_path, pdf_path, pid_path, error_path),
                name="assistant-juridique-word-export",
            )
            process.start()
            process.join(timeout_seconds)
            if process.is_alive():
                process.terminate()
                process.join(5)
                self._stop_created_word(pid_path)
                raise TimeoutError("L’export PDF Word a dépassé le délai maximal")
            if process.exitcode != 0 or not pdf_path.is_file():
                detail = (
                    error_path.read_text(encoding="utf-8")[:1000]
                    if error_path.is_file()
                    else "Le worker Word n’a produit aucun PDF"
                )
                raise RuntimeError(detail)
            return pdf_path.read_bytes()

    def _stop_created_word(self, pid_path: Path) -> None:
        if not pid_path.is_file():
            return
        value = pid_path.read_text(encoding="ascii").strip()
        if not value.isdigit() or int(value) <= 0:
            return
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["taskkill.exe", "/PID", value, "/T", "/F"],
            capture_output=True,
            timeout=15,
            check=False,
            creationflags=flags,
        )


def _word_export_worker(docx_path: Path, pdf_path: Path, pid_path: Path, error_path: Path) -> None:
    word = None
    document = None
    probe = None
    pythoncom = None
    try:
        try:
            import pythoncom as _pythoncom  # type: ignore[import-not-found]
            import win32com.client  # type: ignore[import-not-found]
            import win32process  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("Microsoft Word/pywin32 n'est pas disponible") from exc
        pythoncom = _pythoncom
        pythoncom.CoInitialize()
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        word.AutomationSecurity = 3
        word.Options.SaveNormalPrompt = False
        probe = word.Documents.Add()
        _, word_pid = win32process.GetWindowThreadProcessId(word.ActiveWindow.Hwnd)
        pid_path.write_text(str(word_pid), encoding="ascii")
        probe.Close(False)
        probe = None
        document = word.Documents.Open(
            str(docx_path.resolve()),
            ReadOnly=True,
            AddToRecentFiles=False,
            ConfirmConversions=False,
        )
        document.ExportAsFixedFormat(str(pdf_path.resolve()), 17)
        document.Close(False)
        document = None
    except Exception as exc:
        error_path.write_text(f"{type(exc).__name__}: {exc}"[:1000], encoding="utf-8")
        raise
    finally:
        if probe is not None:
            try:
                probe.Close(False)
            except Exception:
                pass
        if document is not None:
            try:
                document.Close(False)
            except Exception:
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass
        if pythoncom is not None:
            pythoncom.CoUninitialize()
