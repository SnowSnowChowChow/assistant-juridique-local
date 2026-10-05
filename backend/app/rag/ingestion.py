from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.providers.interfaces import EmbeddingProvider, VectorStore
from app.rag.profile import CHUNK_OVERLAP, CHUNK_SIZE
from app.storage.models import LegalChunk, LegalDocument, LegalVersion

ARTICLE_RE = re.compile(r"(?im)^(article\s+(?:[A-Z]+\.?\s*)?[\dA-Z.-]+[^\n]*)$")
logger = logging.getLogger(__name__)


@dataclass(slots=True)
class IngestResult:
    document_id: str
    version_id: str
    chunks_added: int
    unchanged: bool = False
    new_document: bool = False
    chunk_ids: list[str] = field(default_factory=list)


class LegalIngestor:
    def __init__(
        self, embeddings: EmbeddingProvider, vectors: VectorStore,
        *, corpus_lock: asyncio.Lock | None = None,
    ) -> None:
        self.embeddings = embeddings
        self.vectors = vectors
        # Le propriétaire de l'opération (sync, import ou reconstruction) prend
        # ce verrou jusqu'au commit. ingest() peut être appelé dans un savepoint.
        self.corpus_lock = corpus_lock or asyncio.Lock()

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
        normalized = content.replace("\r\n", "\n").replace("\r", "\n")
        if not normalized.strip():
            raise ValueError("Le document ne contient aucun texte à indexer.")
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
        chunk_ids = [chunk.id for chunk in rows]
        try:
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
            # La transaction appartient à l'appelant (sync ou import).
            await db.flush()
        except Exception:
            try:
                await self._discard_ids(chunk_ids)
            except Exception:
                logger.error("Annulation des vecteurs impossible ; index marqué incomplet.")
            raise
        return IngestResult(document.id, version.id, len(rows), new_document=new_document, chunk_ids=chunk_ids)

    async def _discard_ids(self, ids: list[str]) -> None:
        try:
            await self.vectors.delete(ids)
        except Exception:
            await self.vectors.mark_dirty()
            raise

    async def discard(self, result: IngestResult) -> None:
        """À appeler sous corpus_lock après rollback si le commit SQL échoue."""
        if result.chunk_ids:
            await self._discard_ids(result.chunk_ids)

    def _chunk(self, title: str, content: str) -> list[tuple[str | None, str]]:
        matches = list(ARTICLE_RE.finditer(content))
        if not matches:
            return [(None, part) for part in self._split_long(content)]
        chunks: list[tuple[str | None, str]] = []
        if content[: matches[0].start()]:
            chunks.extend((None, part) for part in self._split_long(content[: matches[0].start()]))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
            article = match.group(1).strip()
            for part in self._split_long(content[match.start() : end]):
                chunks.append((article, part))
        return chunks

    def _split_long(
        self, content: str, max_chars: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP,
    ) -> list[str]:
        """Fenêtres bornées même pour un article sans saut de paragraphe.

        Les 200 caractères répétés relient les passages voisins ; aucun
        caractère du texte d'entrée n'est supprimé, y compris les séparateurs.
        """
        if not 0 <= overlap < max_chars:
            raise ValueError("Le recouvrement doit être inférieur à la taille d'un passage.")
        if not content:
            return []
        result = []
        start = 0
        while start < len(content):
            end = min(start + max_chars, len(content))
            result.append(content[start:end])
            if end == len(content):
                break
            start = end - overlap
        return result
