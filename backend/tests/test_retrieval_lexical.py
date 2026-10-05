from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.providers.interfaces import Evidence
from app.rag.reindex import FTS_SCHEMA
from app.rag.retrieval import HybridRetriever, expand_legal_query
from app.storage.database import Base, build_engine
from app.storage.models import LegalChunk, LegalDocument, LegalVersion


class CaptureEmbeddings:
    def __init__(self) -> None:
        self.received: list[str] = []

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.received = list(texts)
        return [[1.0, 0.0] for _ in texts]


class EmptyVectors:
    async def search(self, vector: list[float], *, limit: int) -> list[tuple[str, float]]:
        return []


class CaptureReranker:
    def __init__(self) -> None:
        self.query = ""
        self.received: list[Evidence] = []

    async def rerank(
        self, query: str, evidence: Sequence[Evidence], *, limit: int,
    ) -> list[Evidence]:
        self.query = query
        self.received = list(evidence)
        return self.received[:limit]


@pytest.fixture
async def lexical_db(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    settings = Settings(
        _env_file=None, data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'lexical.db').as_posix()}",
    )
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.execute(text(FTS_SCHEMA))
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            yield db
    finally:
        await engine.dispose()


async def add_fts(db: AsyncSession, identifier: str, content: str) -> None:
    await db.execute(
        text("INSERT INTO legal_chunks_fts(chunk_id,title,article,content) VALUES (:id,'','',:content)"),
        {"id": identifier, "content": content},
    )


def retriever() -> HybridRetriever:
    return HybridRetriever(CaptureEmbeddings(), EmptyVectors(), CaptureReranker())


@pytest.mark.parametrize("query", ["congés annuels", "congé annuel"])
async def test_fts_matches_singular_and_plural_subject(lexical_db: AsyncSession, query: str) -> None:
    await add_fts(lexical_db, "singular", "Le fonctionnaire a droit à un congé annuel.")
    await add_fts(lexical_db, "plural", "Les modalités des congés annuels sont précisées.")
    await add_fts(lexical_db, "other", "Le fonctionnaire a droit à la protection fonctionnelle.")
    matches = await retriever()._lexical(lexical_db, query, 50)
    assert {identifier for identifier, _ in matches} == {"singular", "plural"}


async def test_fts_ignores_question_words_and_splits_apostrophes(lexical_db: AsyncSession) -> None:
    await add_fts(lexical_db, "subject", "Une injonction peut être adressée à un agent.")
    await add_fts(lexical_db, "noise", "Quelles sont les dispositions ?")
    matches = await retriever()._lexical(
        lexical_db, "Quelles sont les conditions pour l'agent et l'injonction ?", 50,
    )
    assert [identifier for identifier, _ in matches] == ["subject"]


async def test_fts_keeps_subject_after_twenty_terms_but_bounds_query_at_sixty_four(
    lexical_db: AsyncSession,
) -> None:
    await add_fts(lexical_db, "subject", "Une astreinte peut être prononcée.")
    await add_fts(lexical_db, "outside-bound", "Horsborne.")
    terms = [f"fantome{index}" for index in range(64)]
    terms[40] = "astreinte"
    matches = await retriever()._lexical(lexical_db, " ".join([*terms, "horsborne"]), 50)
    assert [identifier for identifier, _ in matches] == ["subject"]


@pytest.mark.parametrize("word", ["temps", "corps", "concours", "recours", "permis"])
async def test_fts_keeps_invariable_word_without_truncating_it(
    lexical_db: AsyncSession, word: str,
) -> None:
    await add_fts(lexical_db, "subject", word)
    await add_fts(lexical_db, "different", word[:-1] + "aire")
    matches = await retriever()._lexical(lexical_db, word, 50)
    assert [identifier for identifier, _ in matches] == ["subject"]


async def test_short_lexical_subject_keeps_full_question_for_dense_and_reranking(
    lexical_db: AsyncSession,
) -> None:
    document = LegalDocument(title="Code fictif", category="code", source="legifrance")
    lexical_db.add(document)
    await lexical_db.flush()
    version = LegalVersion(document_id=document.id, content_hash="fixture")
    lexical_db.add(version)
    await lexical_db.flush()
    chunk = LegalChunk(
        version_id=version.id, title="Article fictif", content="Un congé annuel avec traitement.",
    )
    lexical_db.add(chunk)
    await lexical_db.flush()
    await add_fts(lexical_db, chunk.id, chunk.content)
    await lexical_db.commit()
    embeddings = CaptureEmbeddings()
    reranker = CaptureReranker()
    search = HybridRetriever(embeddings, EmptyVectors(), reranker)
    question = "Pour un fonctionnaire titulaire de l'État, présenter les congés annuels et leurs limites."
    matches = await search.search(lexical_db, question, lexical_query="congés annuels")
    assert [item.id for item in matches] == [chunk.id]
    assert embeddings.received == [expand_legal_query(question)]
    assert reranker.query == expand_legal_query(question)


@pytest.mark.parametrize("short_query", [None, "", "   "])
async def test_missing_short_subject_falls_back_to_full_question(
    lexical_db: AsyncSession, monkeypatch: pytest.MonkeyPatch, short_query: str | None,
) -> None:
    search = retriever()
    received: list[str] = []

    async def capture(db: AsyncSession, query: str, limit: int) -> list[tuple[str, float]]:
        received.append(query)
        return []

    monkeypatch.setattr(search, "_lexical", capture)
    question = "Protection fonctionnelle d'un agent"
    assert await search.search(lexical_db, question, lexical_query=short_query) == []
    assert received == [expand_legal_query(question)]
