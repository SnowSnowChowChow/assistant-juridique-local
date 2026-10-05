"""Reconstruction locale explicite : python -m app.rag.reindex [--rechunk].

Arrêter le serveur avant d'ouvrir son stockage Qdrant local. Aucun connecteur
juridique ni génération LLM n'est appelé. Le corpus SQLite reste la référence.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.providers.interfaces import EmbeddingProvider
from app.rag.ingestion import LegalIngestor
from app.rag.profile import CHUNK_SIZE, CHUNKER_VERSION, profile_for_provider, read_json
from app.rag.vector_store import QdrantVectorStore
from app.storage.models import LegalChunk, LegalDocument, LegalVersion, MessageSource

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS legal_chunks_fts USING fts5(
    chunk_id UNINDEXED, title, article, content,
    tokenize='unicode61 remove_diacritics 2'
)
"""


def _reconstruct(rows: Sequence[LegalChunk], old_profile: dict[str, Any]) -> str:
    """Reconstruit tous les caractères encore présents dans le corpus stocké.

    Un index v2 permet de retirer son recouvrement connu. Le corpus ancien ne
    conservait pas les séparateurs originaux : on relie ses passages sans en
    supprimer de texte. La migration archive aussi la base source inchangée.
    """
    if old_profile.get("chunker_version") != CHUNKER_VERSION:
        return "\n\n".join(row.content for row in rows)
    overlap = int(old_profile.get("chunk_overlap", 0))
    size = int(old_profile.get("chunk_size", CHUNK_SIZE))
    parts: list[str] = []
    previous: LegalChunk | None = None
    for row in rows:
        content = row.content
        if (
            previous is not None and overlap and previous.article == row.article
            and len(previous.content) == size
            and previous.content[-overlap:] == content[:overlap]
        ):
            content = content[overlap:]
        parts.append(content)
        previous = row
    return "".join(parts)


async def rebuild_index(
    db: AsyncSession,
    embeddings: EmbeddingProvider,
    vectors: QdrantVectorStore,
    *,
    batch_size: int = 8,
    rechunk: bool = False,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> dict[str, Any]:
    """FTS + tous les vecteurs, même pour les versions dont le hash est inchangé.

    Le nouvel index reste séparé jusqu'au commit SQLite. En cas d'interruption
    après ce commit, le marqueur bloque la recherche jusqu'à la reprise. Un
    changement de modèle seul conserve les identifiants et citations existants.
    """
    if not 1 <= batch_size <= 32:
        raise ValueError("Taille de lot de reconstruction attendue : 1 à 32.")
    if embeddings.dimension != vectors.profile.dimension:
        raise ValueError("Le fournisseur ne correspond pas à la dimension du profil.")
    if rechunk and await db.scalar(select(func.count()).select_from(MessageSource)):
        raise ValueError("Le redécoupage est réservé à un corpus sans historique de citations.")
    old_profile: dict[str, Any] = {}
    if vectors.manifest_path.exists():
        try:
            old_profile = read_json(vectors.manifest_path).get("profile", {})
        except (ValueError, OSError):
            if not rechunk:
                raise ValueError("Manifeste illisible : utiliser --rechunk sur une copie de migration.") from None
    # Cette identité est engagée dans la même transaction que les passages.
    # Elle permet une reprise exacte après commit SQL mais avant publication
    # du manifeste Qdrant (où celui-ci décrit encore l'ancien découpage).
    await db.execute(text("CREATE TABLE IF NOT EXISTS rag_index_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"))
    sql_profile = await db.scalar(text("SELECT value FROM rag_index_metadata WHERE key='profile'"))
    if sql_profile:
        old_profile = json.loads(sql_profile)
    if not rechunk and old_profile and any(
        old_profile.get(key) != vectors.profile.as_dict()[key]
        for key in ("chunker_version", "chunk_size", "chunk_overlap")
    ):
        raise ValueError("Le découpage a changé : une reconstruction avec --rechunk est requise.")
    versions = (await db.execute(
        select(LegalVersion, LegalDocument)
        .join(LegalDocument, LegalDocument.id == LegalVersion.document_id)
        .order_by(LegalVersion.id)
    )).all()
    if versions and not rechunk and not old_profile:
        raise ValueError("Découpage ancien non identifié : utiliser --rechunk sur une copie de migration.")
    collection = await vectors.begin_rebuild()
    commit_started = False
    indexed = 0
    rechunked = 0
    chunker = LegalIngestor(embeddings, vectors)
    try:
        await db.execute(text(FTS_SCHEMA))
        await db.execute(text("DELETE FROM legal_chunks_fts"))
        for version_number, (version, document) in enumerate(versions, start=1):
            rows = list((await db.scalars(
                select(LegalChunk).where(LegalChunk.version_id == version.id).order_by(LegalChunk.ordinal)
            )).all())
            if not rows:
                raise ValueError(f"Version sans passages : {version.id}.")
            if rechunk:
                parts = chunker._chunk(document.title, _reconstruct(rows, old_profile))
                if [(row.article, row.content) for row in rows] != parts:
                    await db.execute(delete(LegalChunk).where(LegalChunk.version_id == version.id))
                    rows = [
                        LegalChunk(version_id=version.id, title=document.title, article=article,
                                   content=content, ordinal=ordinal)
                        for ordinal, (article, content) in enumerate(parts)
                    ]
                    db.add_all(rows)
                    await db.flush()
                    rechunked += 1
            if any(len(row.content) > CHUNK_SIZE for row in rows):
                raise ValueError("Passage trop long : utiliser --rechunk avant activation du profil.")
            for start in range(0, len(rows), batch_size):
                batch = rows[start:start + batch_size]
                encoded = await embeddings.embed([row.content for row in batch])
                items = []
                for row, vector in zip(batch, encoded, strict=True):
                    row.vector_id = row.id
                    await db.execute(
                        text("INSERT INTO legal_chunks_fts(chunk_id,title,article,content) VALUES (:id,:title,:article,:content)"),
                        {"id": row.id, "title": row.title, "article": row.article or "", "content": row.content},
                    )
                    items.append((row.id, vector, {
                        "document_id": document.id, "version_id": version.id, "source": document.source,
                    }))
                await vectors.upsert_rebuild(collection, items)
                indexed += len(batch)
                if progress:
                    progress({"versions_done": version_number - 1, "versions_total": len(versions), "indexed_chunks": indexed})
        await db.flush()
        sql_count = await db.scalar(select(func.count()).select_from(LegalChunk))
        fts_count = await db.scalar(text("SELECT count(*) FROM legal_chunks_fts"))
        if sql_count != indexed or fts_count != indexed:
            raise RuntimeError("Le corpus, FTS et les vecteurs reconstruits ont des comptes différents.")
        await vectors.verify_rebuild(collection, indexed)
        await db.execute(
            text("INSERT INTO rag_index_metadata(key,value) VALUES ('profile',:profile) ON CONFLICT(key) DO UPDATE SET value=excluded.value"),
            {"profile": json.dumps(vectors.profile.as_dict(), sort_keys=True)},
        )
        commit_started = True
        await db.commit()
        await vectors.activate_rebuild(collection, indexed)
    except BaseException:
        if not commit_started:
            await db.rollback()
            await vectors.abort_rebuild(collection)
        # Après commit, garder le marqueur : un index ancien ne doit pas être
        # mélangé au nouveau découpage. Une nouvelle exécution répare l'état.
        raise
    return {
        "profile_id": vectors.profile.profile_id, "collection": collection,
        "versions": len(versions), "chunks": indexed, "indexed_chunks": indexed,
        "rechunked_versions": rechunked,
    }


async def _run(args: argparse.Namespace) -> None:
    from app.config import get_settings
    from app.providers.local import build_embedding_provider
    from app.storage.database import SessionLocal, close_database, initialize_database

    settings = get_settings()
    embeddings = build_embedding_provider(settings)
    vectors = QdrantVectorStore(
        settings.qdrant_path, embeddings.dimension, profile=profile_for_provider(embeddings, settings)
    )
    last_report = -100

    def progress(value: dict[str, int]) -> None:
        nonlocal last_report
        if value["indexed_chunks"] - last_report >= 100:
            print(json.dumps({"phase": "embedding", **value}), file=sys.stderr, flush=True)
            last_report = value["indexed_chunks"]

    try:
        await initialize_database()
        async with SessionLocal() as db:
            result = await rebuild_index(db, embeddings, vectors, batch_size=args.batch_size,
                                         rechunk=args.rechunk, progress=progress)
        print(json.dumps(result, ensure_ascii=False), flush=True)
    finally:
        await vectors.close()
        await close_database()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rechunk", action="store_true", help="Redécouper une copie de corpus sans historique de citations.")
    parser.add_argument("--batch-size", type=int, default=8)
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
