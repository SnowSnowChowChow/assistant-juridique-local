"""Smoke test inside the development app container, with synthetic inputs only."""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from time import perf_counter

import pymupdf
from docx import Document

from app.config import get_settings
from app.documents import build_pdf_exporter
from app.providers.local import LocalOpenAICompatibleLLM


async def verify() -> None:
    # The running API owns the local Qdrant lock. This check only needs the model and PDF.
    settings = get_settings()
    llm = LocalOpenAICompatibleLLM(settings)
    exporter = build_pdf_exporter(settings)
    prompt = "Réponds uniquement avec cette phrase : Test Docker GPU réussi."
    started = perf_counter()
    answer = await llm.complete(
        [{"role": "user", "content": prompt}], thinking=False, max_tokens=64
    )
    elapsed = round(perf_counter() - started, 2)
    if not answer.strip():
        raise RuntimeError("Le modèle n'a renvoyé aucun texte.")

    document = Document()
    document.add_heading("Vérification Docker", level=1)
    document.add_paragraph("Document fictif pour contrôler la conversion PDF.")
    output = io.BytesIO()
    document.save(output)
    pdf = exporter.export(output.getvalue(), Path("/tmp/container-pdf"), timeout_seconds=60)
    with pymupdf.open(stream=pdf, filetype="pdf") as rendered:
        text = "".join(page.get_text() for page in rendered)
        pages = len(rendered)
    if "Document fictif" not in text:
        raise RuntimeError("Le PDF ne contient pas le texte attendu.")

    print(json.dumps({
        "llm_response": answer.strip(),
        "llm_seconds": elapsed,
        "pdf_pages": pages,
        "pdf_bytes": len(pdf),
        "pdf_text_verified": True,
        "legal_quality_tested": False,
    }, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(verify())
