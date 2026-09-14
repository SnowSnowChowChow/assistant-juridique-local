from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.providers.interfaces import EmbeddingProvider, VectorStore
from app.storage.models import LegalChunk, LegalDocument, LegalVersion

ARTICLE_RE = re.compile(r"(?im)^(article\s+(?:[A-Z]+\.?\s*)?[\dA-Z.-]+[^\n]*)$")


@dataclass(slots=True)
class IngestResult:
    document_id: str
    version_id: str
    chunks_added: int
    unchanged: bool = False
    new_document: bool = False


class LegalIngestor:
    def __init__(self, embeddings: EmbeddingProvider, vectors: VectorStore) -> None:
        self.embeddings = embeddings
        self.vectors = vectors

    async def ingest(
        self,
        db: AsyncSession,
        *,
        title: str,
        content: str,
        category: str,
        source: str,
        source_url: str | None = None,
        external_id: str | None = None,
        number: str | None = None,
        version_label: str | None = None,
        effective_from: date | None = None,
        effective_to: date | None = None,
        publication_date: date | None = None,
        is_internal: bool = False,
    ) -> IngestResult:
        normalized = content.replace("\r\n", "\n").strip()
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        document = None
        new_document = False
        if external_id:
            document = await db.scalar(
                select(LegalDocument).where(
                    LegalDocument.external_id == external_id,
                    LegalDocument.source == source,
                )
            )
        if document is None:
            new_document = True
            document = LegalDocument(
                external_id=external_id,
                title=title,
                number=number,
                category=category,
                source=source,
                source_url=source_url,
                is_internal=is_internal,
            )
            db.add(document)
            await db.flush()
        existing = await db.scalar(
            select(LegalVersion).where(
                LegalVersion.document_id == document.id,
                LegalVersion.content_hash == digest,
            )
        )
        if existing:
            return IngestResult(document.id, existing.id, 0, unchanged=True, new_document=False)
        version = LegalVersion(
            document_id=document.id,
            version_label=version_label,
            effective_from=effective_from,
            effective_to=effective_to,
            publication_date=publication_date,
            content_hash=digest,
        )
        db.add(version)
        await db.flush()
        chunks = self._chunk(title, normalized)
        rows: list[LegalChunk] = []
        for ordinal, (article, chunk_text) in enumerate(chunks):
            chunk = LegalChunk(
                version_id=version.id,
                title=title,
                article=article,
                content=chunk_text,
                ordinal=ordinal,
            )
            db.add(chunk)
            rows.append(chunk)
        await db.flush()
        vectors = await self.embeddings.embed([chunk.content for chunk in rows])
        for chunk in rows:
            chunk.vector_id = chunk.id
            await db.execute(
                text(
                    "INSERT INTO legal_chunks_fts(chunk_id,title,article,content) "
                    "VALUES (:id,:title,:article,:content)"
                ),
                {
                    "id": chunk.id,
                    "title": chunk.title,
                    "article": chunk.article or "",
                    "content": chunk.content,
                },
            )
        await self.vectors.upsert(
            [
                (
                    chunk.id,
                    vector,
                    {"document_id": document.id, "version_id": version.id, "source": source},
                )
                for chunk, vector in zip(rows, vectors, strict=True)
            ]
        )
        await db.commit()
        return IngestResult(document.id, version.id, len(rows), new_document=new_document)

    def _chunk(self, title: str, content: str) -> list[tuple[str | None, str]]:
        matches = list(ARTICLE_RE.finditer(content))
        if not matches:
            return [(None, part) for part in self._split_long(content)]
        chunks: list[tuple[str | None, str]] = []
        if content[: matches[0].start()].strip():
            chunks.extend((None, part) for part in self._split_long(content[: matches[0].start()]))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
            article = match.group(1).strip()
            for part in self._split_long(content[match.start() : end].strip()):
                chunks.append((article, part))
        return chunks

    def _split_long(self, content: str, max_chars: int = 6000) -> list[str]:
        if len(content) <= max_chars:
            return [content]
        paragraphs = re.split(r"\n\s*\n", content)
        result: list[str] = []
        current = ""
        for paragraph in paragraphs:
            if current and len(current) + len(paragraph) + 2 > max_chars:
                result.append(current)
                current = paragraph
            else:
                current = f"{current}\n\n{paragraph}".strip()
        if current:
            result.append(current)
        return result
