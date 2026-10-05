from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.providers.interfaces import Evidence
from app.providers.local import HashEmbeddingProvider
from app.rag.retrieval import HybridRetriever
from app.storage.database import Base, build_engine
from app.storage.models import LegalChunk, LegalDocument, LegalVersion


class RankedVectors:
    def __init__(self, ids: list[str]) -> None:
        self.ids = ids

    async def search(self, vector: list[float], *, limit: int) -> list[tuple[str, float]]:
        assert limit == 50
        return [(chunk_id, 1.0) for chunk_id in self.ids[:limit]]


class CaptureReranker:
    def __init__(self) -> None:
        self.received: list[Evidence] = []
        self.limit = 0

    async def rerank(
        self, query: str, evidence: Sequence[Evidence], *, limit: int,
    ) -> list[Evidence]:
        self.received = list(evidence)
        self.limit = limit
        return self.received[:limit]


class RankedRetriever(HybridRetriever):
    def __init__(self, lexical_ids: list[str], dense_ids: list[str], reranker: CaptureReranker) -> None:
        super().__init__(HashEmbeddingProvider(8), RankedVectors(dense_ids), reranker)
        self.lexical_ids = lexical_ids

    async def _lexical(
        self, db: AsyncSession, query: str, limit: int,
    ) -> list[tuple[str, float]]:
        assert limit == 50
        return [(chunk_id, 1.0) for chunk_id in self.lexical_ids[:limit]]


@pytest.mark.parametrize("case", ["current_snapshot", "current_dated", "historical"])
async def test_version_filter_keeps_relevant_passage_beyond_obsolete_top_thirty(
    tmp_path: Path, case: str,
) -> None:
    """Des candidats obsolètes mieux classés ne doivent pas vider la sélection.

    Les rangs de recherche sont imposés ; SQLite choisit réellement la version
    applicable. Le passage utile est 35e, suivi de 30 autres passages valides.
    """
    settings = Settings(
        _env_file=None, data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'shortlist.db').as_posix()}",
    )
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            document = LegalDocument(title="Code fictif", category="code", source="legifrance")
            db.add(document)
            await db.flush()
            versions: dict[str, LegalVersion] = {}
            chunks: dict[str, list[LegalChunk]] = {}
            for label, collected_year in (("old", 2024), ("latest", 2025)):
                snapshot = case == "current_snapshot"
                version = LegalVersion(
                    document_id=document.id, content_hash=label, version_label=label,
                    retrieved_at=datetime(collected_year, 1, 1, tzinfo=timezone.utc),
                    effective_from=None if snapshot else date(1990 if label == "old" else 2025, 1, 1),
                    effective_to=None if snapshot or label == "latest" else date(2024, 12, 31),
                )
                db.add(version)
                await db.flush()
                versions[label] = version
                chunks[label] = [
                    LegalChunk(
                        version_id=version.id, title="Article fictif", article=f"Article {ordinal}",
                        content=f"Passage {ordinal} de la version {label}.", ordinal=ordinal,
                    )
                    for ordinal in range(34)
                ]
                db.add_all(chunks[label])
                await db.flush()
            await db.commit()

            applicable_date = date(2020, 1, 1) if case == "historical" else None
            selected_label = "old" if applicable_date else "latest"
            rejected_label = "latest" if applicable_date else "old"
            selected = [chunk.id for chunk in chunks[selected_label]]
            rejected = [chunk.id for chunk in chunks[rejected_label]]
            # Les 34 premiers candidats des deux moteurs appartiennent à la
            # mauvaise version. Le meilleur passage valide vient ensuite.
            lexical_ids = rejected + selected[:16]
            dense_ids = rejected + [selected[0]] + selected[16:31]
            reranker = CaptureReranker()
            retriever = RankedRetriever(lexical_ids, dense_ids, reranker)
            evidence = await retriever.search(
                db, "règle fictive", applicable_date=applicable_date, limit=100,
            )

            # Les scores égaux conservent l'ordre lexical puis dense de la
            # fusion. La limite 30 porte exclusivement sur les versions valides.
            expected_ids = [selected[0]]
            for lexical_id, dense_id in zip(selected[1:16], selected[16:31], strict=True):
                expected_ids.extend((lexical_id, dense_id))
            assert [item.id for item in reranker.received] == expected_ids[:30]
            assert reranker.received[0].score == pytest.approx(120 / 95)
            assert reranker.received[1].score == pytest.approx(60 / 96)
            assert all(item.metadata["version"] == selected_label for item in reranker.received)
            assert all(item.id not in rejected for item in reranker.received)
            assert reranker.limit == 15
            assert [item.id for item in evidence] == expected_ids[:15]
            expected_date = (applicable_date or date.today()).isoformat()
            assert all(item.metadata["reference_date"] == expected_date for item in evidence)
            assert all(
                item.metadata["applicable_date"] == (applicable_date.isoformat() if applicable_date else None)
                for item in evidence
            )
    finally:
        await engine.dispose()
