from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.providers.interfaces import EmbeddingProvider, Evidence, Reranker, VectorStore
from app.storage.models import LegalChunk, LegalDocument, LegalVersion

FRENCH_STOP_WORDS = {
    "a", "au", "aux", "avec", "ce", "ces", "de", "des", "du", "en", "entre",
    "et", "la", "le", "les", "me", "moi", "parle", "pour", "que", "qui", "sur",
    "une", "un",
}
QUERY_ALIASES = {
    "fonctionne": "fonctionnaire",
    "fonctionaire": "fonctionnaire",
    "contractual": "contractuel",
}
QUERY_EXPANSIONS = {
    # Les textes officiels emploient presque toujours l'intitulé développé,
    # alors que les utilisateurs saisissent couramment seulement « ASA ».
    "asa": (
        "autorisation",
        "autorisations",
        "spéciale",
        "spéciales",
        "absence",
    ),
    "cmo": ("congé", "maladie", "ordinaire"),
    "citis": ("congé", "invalidité", "temporaire", "imputable", "service"),
    "cittis": ("congé", "invalidité", "temporaire", "imputable", "service"),
    "cgfp": ("code", "général", "fonction", "publique"),
    "ps": ("personnel", "surveillance"),
    "pfna": ("poste", "fixe", "non", "administratif", "surveillant", "détention"),
    "pfda": ("poste", "fixe", "administratif", "surveillant"),
    "det": ("détention", "surveillant", "nuit"),
    "adm": ("officier", "pénitentiaire"),
}


def expand_legal_query(query: str) -> str:
    tokens = re.findall(r"[\wÀ-ÿ'-]{2,}", query.casefold())
    expanded = list(tokens)
    for token in tokens:
        expanded.extend(QUERY_EXPANSIONS.get(token, ()))
    return " ".join(expanded)


class HybridRetriever:
    def __init__(
        self, embeddings: EmbeddingProvider, vectors: VectorStore, reranker: Reranker
    ) -> None:
        self.embeddings = embeddings
        self.vectors = vectors
        self.reranker = reranker

    async def search(
        self,
        db: AsyncSession,
        query: str,
        *,
        applicable_date: date | None = None,
        limit: int = 10,
    ) -> list[Evidence]:
        expanded_query = expand_legal_query(query)
        lexical = await self._lexical(db, expanded_query, 50)
        query_vector = (await self.embeddings.embed([expanded_query]))[0]
        dense = await self.vectors.search(query_vector, limit=50)
        fused: dict[str, float] = {}
        for rank, (chunk_id, _) in enumerate(lexical, start=1):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (60 + rank)
        for rank, (chunk_id, _score) in enumerate(dense, start=1):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (60 + rank)
        candidate_ids = [
            item[0] for item in sorted(fused.items(), key=lambda pair: pair[1], reverse=True)[:30]
        ]
        if not candidate_ids:
            return []
        stmt = (
            select(LegalChunk, LegalVersion, LegalDocument)
            .join(LegalVersion, LegalVersion.id == LegalChunk.version_id)
            .join(LegalDocument, LegalDocument.id == LegalVersion.document_id)
            .where(LegalChunk.id.in_(candidate_ids))
        )
        candidate_version = aliased(LegalVersion)
        selected_version = select(candidate_version.id).where(
            candidate_version.document_id == LegalDocument.id
        )
        if applicable_date:
            selected_version = selected_version.where(
                (candidate_version.effective_from.is_(None))
                | (candidate_version.effective_from <= applicable_date),
                (candidate_version.effective_to.is_(None))
                | (candidate_version.effective_to >= applicable_date),
            )
        selected_version = (
            selected_version.order_by(
                candidate_version.effective_from.desc().nullslast(),
                candidate_version.retrieved_at.desc(),
            )
            .limit(1)
            .correlate(LegalDocument)
        )
        stmt = stmt.where(LegalVersion.id == selected_version.scalar_subquery())
        rows = (await db.execute(stmt)).all()
        evidence: list[Evidence] = []
        for chunk, version, document in rows:
            evidence.append(
                Evidence(
                    id=chunk.id,
                    title=chunk.title,
                    text=chunk.content,
                    source_url=document.source_url,
                    source_type=document.source,
                    article=chunk.article,
                    score=fused.get(chunk.id, 0.0) * 60,
                    metadata={
                        "document_id": document.id,
                        "version": version.version_label,
                        "effective_from": (
                            version.effective_from.isoformat() if version.effective_from else None
                        ),
                        "effective_to": (
                            version.effective_to.isoformat() if version.effective_to else None
                        ),
                        "category": document.category,
                    },
                )
            )
        return await self.reranker.rerank(expanded_query, evidence, limit=min(limit, 15))

    async def _lexical(self, db: AsyncSession, query: str, limit: int) -> list[tuple[str, float]]:
        raw_terms = re.findall(r"[\wÀ-ÿ'-]{2,}", query.casefold())
        terms: list[str] = []
        for term in raw_terms:
            term = QUERY_ALIASES.get(term, term)
            if term in FRENCH_STOP_WORDS or len(term) < 3 or term in terms:
                continue
            terms.append(term)
            if len(terms) == 20:
                break
        if not terms:
            return []
        fts_query = " OR ".join(f'"{term.replace(chr(34), "")}"' for term in terms)
        try:
            rows = await db.execute(
                text(
                    """
                    SELECT chunk_id, bm25(legal_chunks_fts) AS rank
                    FROM legal_chunks_fts
                    WHERE legal_chunks_fts MATCH :query
                    ORDER BY rank
                    LIMIT :limit
                    """
                ),
                {"query": fts_query, "limit": limit},
            )
            return [(str(row.chunk_id), -float(row.rank)) for row in rows]
        except Exception:
            # PostgreSQL remplacera FTS5 en phase 2 ; ce repli garde les tests portables.
            stmt = (
                select(LegalChunk.id).where(LegalChunk.content.ilike(f"%{terms[0]}%")).limit(limit)
            )
            ids = (await db.scalars(stmt)).all()
            return [(chunk_id, 1.0) for chunk_id in ids]
