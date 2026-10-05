from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.providers.local import HashEmbeddingProvider
from app.rag.ingestion import LegalIngestor
from app.rag.profile import CHUNK_OVERLAP, CHUNK_SIZE, IndexProfile, read_json
from app.rag.reindex import FTS_SCHEMA, _reconstruct, rebuild_index
from app.rag.vector_store import IndexProfileError, QdrantVectorStore
from app.storage.database import Base
from app.storage.models import LegalChunk, LegalDocument, LegalVersion


@pytest.fixture
async def corpus(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'corpus.db').as_posix()}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.execute(text(FTS_SCHEMA))
    embeddings = HashEmbeddingProvider(8)
    vectors = QdrantVectorStore(tmp_path / "qdrant", 8, profile=IndexProfile("hash", "fixture", "1", 8))
    await vectors.initialize()
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            yield db, embeddings, vectors
    finally:
        await vectors.close()
        await engine.dispose()


async def ingest_fixture(db, embeddings, vectors, content="Texte synthétique à retrouver."):
    result = await LegalIngestor(embeddings, vectors).ingest(
        db, title="Source fictive", content=content, category="note", source="fixture", external_id="fixture"
    )
    await db.commit()
    return result


def test_chunking_bounds_a_single_long_paragraph_without_losing_text() -> None:
    content = "Début—" + ("abcé\t" * 4800) + "—FIN"
    ingestor = LegalIngestor(HashEmbeddingProvider(8), None)  # type: ignore[arg-type]
    chunks = ingestor._split_long(content)
    assert len(chunks) > 3
    assert all(0 < len(chunk) <= CHUNK_SIZE for chunk in chunks)
    assert all(previous[-CHUNK_OVERLAP:] == following[:CHUNK_OVERLAP]
               for previous, following in zip(chunks, chunks[1:], strict=False))
    assert chunks[0] + "".join(chunk[CHUNK_OVERLAP:] for chunk in chunks[1:]) == content


def test_article_boundaries_and_whitespace_are_preserved() -> None:
    content = " \nPréambule\n\nArticle L. 10\n" + "X" * 13000 + "\n\nArticle 11\nFin. \n"
    ingestor = LegalIngestor(HashEmbeddingProvider(8), None)  # type: ignore[arg-type]
    parts = ingestor._chunk("Fixture", content)
    assert parts[0][0] is None
    assert parts[-1][0] == "Article 11"
    assert all(len(part) <= CHUNK_SIZE for _, part in parts)
    rows = [LegalChunk(title="Fixture", article=article, content=part, ordinal=ordinal)
            for ordinal, (article, part) in enumerate(parts)]
    assert _reconstruct(rows, IndexProfile("hash", "fixture", "1", 8).as_dict()) == content


@pytest.mark.parametrize("changed", [
    {"provider": "bge-m3"}, {"model": "different-model"}, {"revision": "different-revision"},
])
async def test_index_rejects_profile_changes_even_when_dimension_is_equal(tmp_path, changed) -> None:
    profile = IndexProfile("hash", "fixture", "1", 8)
    old = QdrantVectorStore(tmp_path, 8, profile=profile)
    await old.initialize()
    manifest = old.manifest_path.read_bytes()
    await old.close()
    new = QdrantVectorStore(tmp_path, 8, profile=replace(profile, **changed))
    try:
        assert (await new.status())["state"] == "mismatch"
        with pytest.raises(IndexProfileError, match="incompatible"):
            await new.search([0.0] * 8, limit=1)
        assert new.manifest_path.read_bytes() == manifest
    finally:
        await new.close()


async def test_legacy_collection_cannot_be_silently_adopted(tmp_path) -> None:
    vectors = QdrantVectorStore(tmp_path, 8, profile=IndexProfile("hash", "fixture", "1", 8))
    await vectors._create_collection("legal_chunks_v1")
    try:
        with pytest.raises(IndexProfileError, match="sans manifeste"):
            await vectors.initialize()
        assert not vectors.manifest_path.exists()
        assert (await vectors.status())["ready"] is False
    finally:
        await vectors.close()


async def test_unchanged_ingestion_is_persisted_only_by_caller_commit(corpus) -> None:
    db, embeddings, vectors = corpus
    ingestor = LegalIngestor(embeddings, vectors)
    result = await ingestor.ingest(db, title="Fixture", content="Texte conservé.", category="note",
                                  source="fixture", external_id="fixture")
    async with async_sessionmaker(db.bind, expire_on_commit=False)() as other:
        assert await other.scalar(select(func.count()).select_from(LegalDocument)) == 0
    await db.commit()
    async with async_sessionmaker(db.bind, expire_on_commit=False)() as other:
        assert await other.get(LegalDocument, result.document_id) is not None
        assert await other.get(LegalVersion, result.version_id) is not None
    unchanged = await ingestor.ingest(db, title="Fixture", content="Texte conservé.", category="note",
                                     source="fixture", external_id="fixture")
    assert unchanged.unchanged and not unchanged.chunk_ids
    assert await db.scalar(select(func.count()).select_from(LegalVersion)) == 1


async def test_rebuild_reembeds_unchanged_chunks_and_recreates_fts(corpus) -> None:
    db, embeddings, vectors = corpus
    result = await ingest_fixture(db, embeddings, vectors)
    old_ids = list((await db.scalars(select(LegalChunk.id))).all())
    old_manifest = read_json(vectors.manifest_path)
    await db.execute(text("DELETE FROM legal_chunks_fts"))
    await db.commit()
    vectors.profile = replace(vectors.profile, revision="2")

    class CountingEmbeddings(HashEmbeddingProvider):
        calls = 0

        async def embed(self, texts):
            self.calls += 1
            return await super().embed(texts)

    replacement = CountingEmbeddings(8)
    report = await rebuild_index(db, replacement, vectors)
    assert replacement.calls == 1
    assert report["versions"] == 1 and report["indexed_chunks"] == 1
    assert list((await db.scalars(select(LegalChunk.id))).all()) == old_ids
    assert (await db.get(LegalVersion, result.version_id)) is not None
    assert await db.scalar(text("SELECT count(*) FROM legal_chunks_fts")) == 1
    assert (await vectors.status())["ready"] is True
    assert read_json(vectors.manifest_path)["collection"] != old_manifest["collection"]


async def test_rebuild_embedding_failure_restores_sql_and_keeps_active_index(corpus) -> None:
    db, embeddings, vectors = corpus
    await ingest_fixture(db, embeddings, vectors, "X" * 15000)
    before = vectors.manifest_path.read_bytes()
    old_ids = list((await db.scalars(select(LegalChunk.id))).all())

    class FailingEmbeddings(HashEmbeddingProvider):
        calls = 0

        async def embed(self, texts):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("failure fixture")
            return await super().embed(texts)

    with pytest.raises(RuntimeError, match="failure fixture"):
        await rebuild_index(db, FailingEmbeddings(8), vectors, batch_size=1)
    assert vectors.manifest_path.read_bytes() == before
    assert not vectors.pending_path.exists()
    assert list((await db.scalars(select(LegalChunk.id))).all()) == old_ids
    assert await db.scalar(text("SELECT count(*) FROM legal_chunks_fts")) == len(old_ids)
    assert (await vectors.status())["ready"] is True


async def test_interruption_after_sql_commit_requires_recovery_without_duplicating_overlap(corpus, monkeypatch) -> None:
    db, embeddings, vectors = corpus
    document = LegalDocument(title="Legacy", category="note", source="fixture")
    db.add(document)
    await db.flush()
    version = LegalVersion(document_id=document.id, content_hash="legacy-hash")
    db.add(version)
    await db.flush()
    db.add(LegalChunk(version_id=version.id, title="Legacy", content="A" * 15000, ordinal=0))
    await db.commit()
    # Une collection héritée ne décrit pas encore le nouveau chunker.
    vectors.manifest_path.unlink()
    activate = vectors.activate_rebuild

    async def fail_activation(*args, **kwargs):
        raise RuntimeError("activation interrupted")

    monkeypatch.setattr(vectors, "activate_rebuild", fail_activation)
    with pytest.raises(RuntimeError, match="activation interrupted"):
        await rebuild_index(db, embeddings, vectors, rechunk=True)
    old_rows = list((await db.scalars(select(LegalChunk).order_by(LegalChunk.ordinal))).all())
    old_ids = [row.id for row in old_rows]
    assert (await vectors.status())["state"] == "incomplete"
    with pytest.raises(IndexProfileError, match="incomplète"):
        await vectors.search([0.0] * 8, limit=1)
    monkeypatch.setattr(vectors, "activate_rebuild", activate)
    report = await rebuild_index(db, embeddings, vectors, rechunk=True)
    assert report["indexed_chunks"] == len(old_ids)
    rows = list((await db.scalars(select(LegalChunk).order_by(LegalChunk.ordinal))).all())
    assert [row.id for row in rows] == old_ids
    assert _reconstruct(rows, vectors.profile.as_dict()) == "A" * 15000
    assert not vectors.pending_path.exists()


async def test_partial_upsert_is_removed_when_ingestion_fails(corpus, monkeypatch) -> None:
    db, embeddings, vectors = corpus
    original = vectors.upsert

    async def fail_after_write(items):
        await original(items[:1])
        raise RuntimeError("upsert partial fixture")

    monkeypatch.setattr(vectors, "upsert", fail_after_write)
    with pytest.raises(RuntimeError, match="upsert partial fixture"):
        await LegalIngestor(embeddings, vectors).ingest(db, title="Fixture", content="X" * 15000,
                                                     category="note", source="fixture")
    await db.rollback()
    assert (await vectors.status())["indexed_chunks"] == 0
    assert await db.scalar(select(func.count()).select_from(LegalChunk)) == 0


async def test_failed_vector_cleanup_blocks_search_until_rebuild(corpus, monkeypatch) -> None:
    db, embeddings, vectors = corpus
    ingestor = LegalIngestor(embeddings, vectors)
    result = await ingestor.ingest(db, title="Fixture", content="Texte provisoire.", category="note", source="fixture")
    await db.rollback()

    async def fail_delete(ids):
        raise RuntimeError("cleanup failed fixture")

    monkeypatch.setattr(vectors, "delete", fail_delete)
    with pytest.raises(RuntimeError, match="cleanup failed fixture"):
        await ingestor.discard(result)
    assert vectors.dirty_path.exists()
    assert (await vectors.status())["state"] == "incomplete"
    with pytest.raises(IndexProfileError, match="incomplète"):
        await vectors.search([0.0] * 8, limit=1)
    report = await rebuild_index(db, embeddings, vectors)
    assert report["indexed_chunks"] == 0
    assert not vectors.dirty_path.exists()
    assert (await vectors.status())["state"] == "empty"
