from __future__ import annotations

import re
from datetime import date, timezone

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.providers.interfaces import EmbeddingProvider, Evidence, Reranker, VectorStore
from app.storage.models import LegalChunk, LegalDocument, LegalVersion

FRENCH_STOP_WORDS = {
    "a", "au", "aux", "avec", "ce", "ces", "de", "des", "du", "en", "entre",
    "et", "la", "le", "les", "me", "moi", "parle", "pour", "que", "qui", "sur",
    "une", "un",
    "aucun", "aucune", "comment", "concernant", "dans", "dont",
    "elle", "elles", "est", "expliquer", "il", "ils", "leur", "leurs", "mais", "mes", "ne", "nos",
    "notre", "nous", "on", "ou", "où", "pourquoi", "présentation", "présenter",
    "quand", "quel", "quelle", "quelles", "quels", "quoi",
    "sa", "se", "ses", "si", "son", "sont", "vos", "votre", "vous",
}
INVARIABLE_PLURALS = {"concours", "corps", "permis", "recours", "temps"}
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
        lexical_query: str | None = None,
    ) -> list[Evidence]:
        expanded_query = expand_legal_query(query)
        # Un sujet court évite que les consignes de rédaction noient FTS.
        # La question complète conserve le contexte pour le dense/reclassement.
        lexical = await self._lexical(
            db, expand_legal_query(lexical_query) if lexical_query and lexical_query.strip() else expanded_query, 50,
        )
        query_vector = (await self.embeddings.embed([expanded_query]))[0]
        dense = await self.vectors.search(query_vector, limit=50)
        fused: dict[str, float] = {}
        for rank, (chunk_id, _) in enumerate(lexical, start=1):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (60 + rank)
        for rank, (chunk_id, _score) in enumerate(dense, start=1):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (60 + rank)
        candidate_ids = [
            item[0] for item in sorted(fused.items(), key=lambda pair: pair[1], reverse=True)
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
        reference_date = applicable_date or date.today()
        selected_version = selected_version.where(
            (candidate_version.effective_from.is_(None))
            | (candidate_version.effective_from <= reference_date),
            (candidate_version.effective_to.is_(None))
            | (candidate_version.effective_to >= reference_date),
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
        # Les deux recherches fournissent au plus 100 candidats distincts.
        # Éliminer les versions non retenues avant la limite évite qu'elles
        # occupent les 30 places réservées au reclassement des passages utiles.
        rows_by_id = {row[0].id: row for row in (await db.execute(stmt)).all()}
        rows = [rows_by_id[chunk_id] for chunk_id in candidate_ids if chunk_id in rows_by_id][:30]
        evidence: list[Evidence] = []
        for chunk, version, document in rows:
            verified = bool(
                version.effective_from is not None
                and version.effective_to is not None
                and version.effective_from <= reference_date <= version.effective_to
            )
            retrieved_at = version.retrieved_at
            if retrieved_at is not None and retrieved_at.tzinfo is None:
                retrieved_at = retrieved_at.replace(tzinfo=timezone.utc)
            evidence.append(
                Evidence(
                    id=chunk.id,
                    title=chunk.title,
                    text=chunk.content,
                    source_url=document.source_url,
                    source_type=document.source,
                    article=chunk.article,
                    decision_date=(
                        version.publication_date if document.category.startswith("jurisprudence") else None
                    ),
                    decision_number=(
                        document.number if document.category.startswith("jurisprudence") else None
                    ),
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
                        "retrieved_at": retrieved_at.isoformat() if retrieved_at else None,
                        "publication_date": version.publication_date.isoformat() if version.publication_date else None,
                        "applicable_date": applicable_date.isoformat() if applicable_date else None,
                        "reference_date": reference_date.isoformat(),
                        "applicability_verified": verified,
                        "applicability_status": "verified" if verified else "unknown",
                        "category": document.category,
                    },
                )
            )
        return await self.reranker.rerank(expanded_query, evidence, limit=min(limit, 15))

    async def _lexical(self, db: AsyncSession, query: str, limit: int) -> list[tuple[str, float]]:
        # Séparer les apostrophes évite de chercher la phrase « l agent »
        # quand la source contient simplement « agent ».
        raw_terms = re.findall(r"[\wÀ-ÿ-]{2,}", query.casefold())
        terms: list[str] = []
        for term in raw_terms:
            term = QUERY_ALIASES.get(term, term)
            if term in FRENCH_STOP_WORDS or len(term) < 3:
                continue
            # unicode61 neutralise les accents, mais ne rapproche pas les
            # singuliers/pluriels : « congés annuels » devient congé* annuel*.
            if len(term) > 4 and term.endswith("s") and term not in INVARIABLE_PLURALS:
                term = term[:-1]
            if term in terms:
                continue
            terms.append(term)
            if len(terms) == 64:
                break
        if not terms:
            return []
        fts_query = " OR ".join(f'"{term.replace(chr(34), "")}"*' for term in terms)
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
