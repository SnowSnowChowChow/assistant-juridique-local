from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.cancellation import await_completion
from app.providers.interfaces import EmbeddingProvider, VectorStore
from app.rag.profile import CHUNK_OVERLAP, CHUNK_SIZE
from app.storage.models import LegalChunk, LegalDocument, LegalVersion, new_id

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
        # Un SyncRun peut déjà avoir des compteurs modifiés dans cette session.
        # Les prélectures ne doivent pas déclencher leur UPDATE automatique.
        with db.no_autoflush:
            if external_id:
                document = await db.scalar(
                    select(LegalDocument).where(
                        LegalDocument.external_id == external_id,
                        LegalDocument.source == source,
                    )
                )
            if document is not None:
                existing = await db.scalar(
                    select(LegalVersion).where(
                        LegalVersion.document_id == document.id,
                        LegalVersion.content_hash == digest,
                    )
                )
                if existing:
                    return IngestResult(document.id, existing.id, 0, unchanged=True, new_document=False)
        new_document = document is None
        if new_document:
            document = LegalDocument(
                id=new_id(),
                external_id=external_id,
                title=title,
                number=number,
                category=category,
                source=source,
                source_url=source_url,
                is_internal=is_internal,
            )
        assert document is not None
        version = LegalVersion(
            id=new_id(),
            document_id=document.id,
            version_label=version_label,
            effective_from=effective_from,
            effective_to=effective_to,
            publication_date=publication_date,
            content_hash=digest,
        )
        chunks = self._chunk(title, normalized)
        rows: list[LegalChunk] = []
        for ordinal, (article, chunk_text) in enumerate(chunks):
            chunk = LegalChunk(
                id=new_id(),
                version_id=version.id,
                title=title,
                article=article,
                content=chunk_text,
                ordinal=ordinal,
            )
            chunk.vector_id = chunk.id
            rows.append(chunk)
        # Aucun objet préparé n'est ajouté à la session avant la fin du calcul
        # CPU. Les UUID sont déjà définitifs et serviront aussi dans Qdrant.
        vectors: list[list[float]] = []
        for start in range(0, len(rows), 8):
            # Un appel BGE détient le verrou modèle pendant tout son encode.
            # Des appels séparés permettent aux recherches interactives déjà
            # en attente de prendre ce verrou entre deux lots de l'import.
            batch = rows[start:start + 8]
            encoded = await self.embeddings.embed([chunk.content for chunk in batch])
            if len(encoded) != len(batch):
                raise ValueError("Le fournisseur n'a pas calculé un vecteur par passage.")
            vectors.extend(encoded)
        vector_items = [
            (chunk.id, vector, {"document_id": document.id, "version_id": version.id, "source": source})
            for chunk, vector in zip(rows, vectors, strict=True)
        ]
        if any(len(vector) != self.embeddings.dimension for _, vector, _ in vector_items):
            raise ValueError("La dimension des vecteurs calculés ne correspond pas au fournisseur.")
        if new_document:
            db.add(document)
            await db.flush()
        db.add(version)
        await db.flush()
        db.add_all(rows)
        await db.flush()
        await db.execute(
            text(
                "INSERT INTO legal_chunks_fts(chunk_id,title,article,content) "
                "VALUES (:id,:title,:article,:content)"
            ),
            [
                {
                    "id": chunk.id,
                    "title": chunk.title,
                    "article": chunk.article or "",
                    "content": chunk.content,
                }
                for chunk in rows
            ],
        )
        chunk_ids = [chunk.id for chunk in rows]
        try:
            await self.vectors.upsert(vector_items)
            # La transaction appartient à l'appelant (sync ou import).
            await db.flush()
        except BaseException:
            cleanup_task = asyncio.create_task(self._discard_ids(chunk_ids))
            try:
                await await_completion(cleanup_task)
            except BaseException:
                if cleanup_task.cancelled() or cleanup_task.exception() is not None:
                    logger.error("Annulation des vecteurs impossible ; index marqué incomplet.")
            raise
        return IngestResult(document.id, version.id, len(rows), new_document=new_document, chunk_ids=chunk_ids)

    async def _discard_ids(self, ids: list[str]) -> None:
        try:
            await self.vectors.delete(ids)
        except BaseException:
            await await_completion(self.vectors.mark_dirty())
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
