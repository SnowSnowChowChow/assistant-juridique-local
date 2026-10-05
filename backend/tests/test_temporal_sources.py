from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import Settings
from app.orchestration.agent import source_temporal_context
from app.providers.interfaces import Evidence
from app.rag.retrieval import HybridRetriever
from app.storage.database import Base, build_engine
from app.storage.models import LegalChunk, LegalDocument, LegalVersion


class FixedEmbeddings:
    async def embed(self, texts) -> list[list[float]]:
        return [[0.0, 0.0] for _ in texts]


class FixedVectors:
    def __init__(self, ids: list[str]) -> None:
        self.ids = ids

    async def search(self, query_vector, *, limit: int) -> list[tuple[str, float]]:
        return [(item, 1.0) for item in self.ids[:limit]]


class PreserveEvidence:
    async def rerank(self, query, evidence, *, limit: int) -> list[Evidence]:
        return list(evidence[:limit])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("effective_from", "effective_to", "expected_verified"),
    [
        (None, None, False),
        (date(2019, 1, 1), None, False),
        (None, date(2021, 1, 1), False),
        (date(2019, 1, 1), date(2021, 1, 1), True),
    ],
)
async def test_snapshot_collection_date_does_not_prove_historical_applicability(
    tmp_path: Path, effective_from: date | None, effective_to: date | None,
    expected_verified: bool,
) -> None:
    settings = Settings(
        _env_file=None, data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'dates.db').as_posix()}",
    )
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            document = LegalDocument(title="Code fictif", category="code", source="legifrance")
            db.add(document)
            await db.flush()
            version = LegalVersion(
                document_id=document.id, content_hash="snapshot-hash", version_label="2026-10-05",
                retrieved_at=datetime(2026, 10, 5, 9, tzinfo=timezone.utc),
                effective_from=effective_from, effective_to=effective_to,
            )
            db.add(version)
            await db.flush()
            chunk = LegalChunk(version_id=version.id, title="Article fictif", content="Règle fictive")
            db.add(chunk)
            await db.commit()
            retriever = HybridRetriever(FixedEmbeddings(), FixedVectors([chunk.id]), PreserveEvidence())
            evidence = await retriever.search(db, "règle", applicable_date=date(2020, 1, 1))
            assert len(evidence) == 1
            source = evidence[0]
            assert source.metadata["applicable_date"] == "2020-01-01"
            assert source.metadata["retrieved_at"] == "2026-10-05T09:00:00+00:00"
            assert source.metadata["applicability_verified"] is expected_verified
            context = source_temporal_context(source)
            assert "collecte : 2026-10-05" in context
            assert "date demandée : 2020-01-01" in context
            if expected_verified:
                assert "bornes temporelles renseignées et compatibles" in context
            else:
                assert "applicabilité historique non vérifiée" in context
    finally:
        await engine.dispose()


def test_sources_without_date_metadata_remain_explicitly_unverified() -> None:
    context = source_temporal_context(Evidence(id="S1", title="Source fictive", text="Extrait"))
    assert "application du inconnue au inconnue" in context
    assert "applicabilité historique non vérifiée" in context


@pytest.mark.asyncio
async def test_without_historical_date_retrieval_excludes_known_future_and_expired_versions(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None, data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'current.db').as_posix()}",
    )
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    today = date.today()
    periods = {
        "current": (today - timedelta(days=30), today + timedelta(days=30)),
        "future": (today + timedelta(days=31), today + timedelta(days=100)),
        "expired": (today - timedelta(days=100), today - timedelta(days=1)),
    }
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            document = LegalDocument(title="Code fictif", category="code", source="legifrance")
            db.add(document)
            await db.flush()
            chunk_ids: list[str] = []
            for label, (start, end) in periods.items():
                version = LegalVersion(
                    document_id=document.id, content_hash=label, version_label=label,
                    effective_from=start, effective_to=end,
                )
                db.add(version)
                await db.flush()
                chunk = LegalChunk(version_id=version.id, title=label, content="Règle fictive")
                db.add(chunk)
                await db.flush()
                chunk_ids.append(chunk.id)
            await db.commit()
            retriever = HybridRetriever(FixedEmbeddings(), FixedVectors(chunk_ids), PreserveEvidence())
            evidence = await retriever.search(db, "règle")
            assert len(evidence) == 1
            assert evidence[0].metadata["version"] == "current"
            assert evidence[0].metadata["reference_date"] == today.isoformat()
            assert evidence[0].metadata["applicability_verified"] is True
    finally:
        await engine.dispose()
