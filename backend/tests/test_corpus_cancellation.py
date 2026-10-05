from __future__ import annotations

import asyncio
import io
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.datastructures import Headers

from app.api.documents import upload_document
from app.config import Settings
from app.documents import ExtractorRegistry
from app.documents.malware import DisabledMalwareScanner
from app.legal_sources.piste import PisteClient
from app.legal_sources.sync import LegalSyncService
from app.providers.interfaces import Evidence
from app.providers.local import BGEEmbeddingProvider, BGEReranker, HashEmbeddingProvider
from app.rag.ingestion import LegalIngestor
from app.rag.profile import IndexProfile
from app.rag.reindex import FTS_SCHEMA
from app.rag.vector_store import IndexProfileError, QdrantVectorStore
from app.storage.database import Base, build_engine
from app.storage.encrypted_files import EncryptedFileStore
from app.storage.models import Attachment, LegalChunk, LegalDocument, SyncRun, User


@pytest.fixture
async def corpus_writes(tmp_path: Path):
    settings = Settings(
        _env_file=None, data_dir=tmp_path / "files", env="test", malware_scanner="disabled",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'corpus.db').as_posix()}",
        piste_client_id="", piste_client_secret="", automatic_source_sync=False,
    )
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.execute(text(FTS_SCHEMA))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    vectors = QdrantVectorStore(tmp_path / "qdrant", 8, profile=IndexProfile("hash", "fixture", "1", 8))
    await vectors.initialize()
    ingestor = LegalIngestor(HashEmbeddingProvider(8), vectors)
    services = SimpleNamespace(
        settings=settings, files=EncryptedFileStore(settings), extractors=ExtractorRegistry(),
        scanner=DisabledMalwareScanner(), corpus_lock=ingestor.corpus_lock,
        ingestor=ingestor, vectors=vectors,
    )
    async with factory() as db:
        user = User(username="cancel-fixture", display_name="Fixture", password_hash="fixture", role="admin")
        db.add(user)
        await db.commit()
        async with ingestor.corpus_lock:
            await ingestor.ingest(
                db, title="Base fictive", content="Article 1\nSource initiale fictive.",
                category="note", source="fixture", external_id="baseline",
            )
            await db.commit()
        run = SyncRun(source="legifrance")
        db.add(run)
        await db.commit()
    sync = LegalSyncService(ingestor, PisteClient(settings))
    try:
        yield SimpleNamespace(
            factory=factory, services=services, sync=sync,
            context=SimpleNamespace(user=user), run_id=run.id,
        )
    finally:
        await vectors.close()
        await engine.dispose()


async def write_document(env, db, operation: str) -> None:
    if operation == "upload":
        file = UploadFile(
            file=io.BytesIO(b"Article 2\nDocument fictif pour tester une interruption."),
            filename="cancel-fixture.txt", headers=Headers({"content-type": "text/plain"}),
        )
        await upload_document(
            file=file, category="reference", conversation_id=None,
            context=env.context, db=db, services=env.services,
        )
    else:
        run = await db.get(SyncRun, env.run_id)
        async with env.services.corpus_lock:
            await env.sync._ingest_document(
                db, run, is_code=True, title="Code fictif", content="Article 2\nDocument fictif.",
                category="code", source="legifrance", external_id="second",
            )


async def assert_sql_documents(env, expected: int, attachments: int = 0) -> None:
    async with env.factory() as db:
        assert await db.scalar(select(func.count()).select_from(LegalDocument)) == expected
        assert await db.scalar(select(func.count()).select_from(LegalChunk)) == expected
        assert await db.scalar(text("SELECT count(*) FROM legal_chunks_fts")) == expected
        assert await db.scalar(select(func.count()).select_from(Attachment)) == attachments


@pytest.mark.parametrize("operation", ["upload", "sync"])
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_cancelled_thread_upsert_keeps_lock_until_done_then_compensates(
    corpus_writes, monkeypatch, operation, cleanup_fails,
) -> None:
    env = corpus_writes
    vectors = env.services.vectors
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    calls: list[str] = []
    original_upsert, original_delete = vectors.client.upsert, vectors.client.delete
    probe_id = str(uuid.uuid4())

    def blocked_upsert(*args, **kwargs):
        calls.append("insert-started")
        loop.call_soon_threadsafe(started.set)
        if not release.wait(5):
            raise RuntimeError("Test worker was not released")
        result = original_upsert(*args, **kwargs)
        calls.append("insert-finished")
        return result

    def tracked_delete(*args, **kwargs):
        probe = kwargs["points_selector"].points == [probe_id]
        calls.append("probe-delete" if probe else "compensating-delete")
        if cleanup_fails and not probe:
            raise RuntimeError("Fictitious cleanup failure")
        return original_delete(*args, **kwargs)

    monkeypatch.setattr(vectors.client, "upsert", blocked_upsert)
    monkeypatch.setattr(vectors.client, "delete", tracked_delete)

    async def execute() -> None:
        async with env.factory() as db:
            if operation == "sync":
                async def source(db, run, errors):
                    await env.sync._ingest_document(
                        db, run, is_code=True, title="Code fictif", content="Article 2\nDocument fictif.",
                        category="code", source="legifrance", external_id="second",
                    )
                monkeypatch.setattr(env.sync, "_sync_codes", source)
                await env.sync.run(db, await db.get(SyncRun, env.run_id), ["legifrance"])
            else:
                await write_document(env, db, operation)

    task = asyncio.create_task(execute())
    probe = None
    try:
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        probe = asyncio.create_task(vectors.delete([probe_id]))
        await asyncio.sleep(0)
        task.cancel()  # A second shutdown request must not abandon the worker.
        await asyncio.sleep(0)
        assert not task.done() and vectors._lock.locked()
        assert not probe.done() and calls == ["insert-started"]
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
        await asyncio.wait_for(probe, 2)
    finally:
        release.set()
        await asyncio.gather(task, *([probe] if probe else []), return_exceptions=True)
    assert calls.index("insert-finished") < calls.index("probe-delete")
    assert calls.index("insert-finished") < calls.index("compensating-delete")
    await assert_sql_documents(env, 1)
    assert not list(env.services.settings.data_dir.rglob("*.enc"))
    count = vectors.client.count(vectors.collection, exact=True).count
    assert count == (2 if cleanup_fails else 1)
    assert vectors.dirty_path.exists() is cleanup_fails
    if cleanup_fails:
        assert (await vectors.status())["ready"] is False
        with pytest.raises(IndexProfileError, match="incomplète"):
            await vectors.search([1.0] + [0.0] * 7, limit=1)
    else:
        assert (await vectors.status())["ready"] is True
    if operation == "sync":
        async with env.factory() as db:
            run = await db.get(SyncRun, env.run_id)
            assert run.status == "failed" and run.completed_at is not None
            assert run.texts_added == 0
            assert "interrompue" in run.errors_json


@pytest.mark.parametrize("operation", ["upload", "sync"])
async def test_embedding_cancellation_does_not_dirty_unchanged_index(corpus_writes, monkeypatch, operation) -> None:
    env = corpus_writes
    started = asyncio.Event()

    async def paused_embedding(texts):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(env.services.ingestor.embeddings, "embed", paused_embedding)

    async def execute():
        async with env.factory() as db:
            await write_document(env, db, operation)

    task = asyncio.create_task(execute())
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    await assert_sql_documents(env, 1)
    assert not env.services.vectors.dirty_path.exists()
    assert (await env.services.vectors.status())["indexed_chunks"] == 1
    assert not list(env.services.settings.data_dir.rglob("*.enc"))


@pytest.mark.parametrize("operation", ["upload", "sync"])
async def test_cancellation_after_upsert_before_ingest_returns_removes_vectors(
    corpus_writes, monkeypatch, operation,
) -> None:
    env = corpus_writes
    inserted = asyncio.Event()

    async def execute():
        async with env.factory() as db:
            original_flush = db.flush
            flushes = 0

            async def paused_final_flush(objects=None):
                nonlocal flushes
                flushes += 1
                if flushes == 4:
                    inserted.set()
                    await asyncio.Event().wait()
                await original_flush(objects)

            monkeypatch.setattr(db, "flush", paused_final_flush)
            await write_document(env, db, operation)

    task = asyncio.create_task(execute())
    await asyncio.wait_for(inserted.wait(), 2)
    assert env.services.vectors.client.count(env.services.vectors.collection, exact=True).count == 2
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    await assert_sql_documents(env, 1)
    assert (await env.services.vectors.status())["indexed_chunks"] == 1
    assert not env.services.vectors.dirty_path.exists()
    assert not list(env.services.settings.data_dir.rglob("*.enc"))


@pytest.mark.parametrize("operation", ["upload", "sync"])
async def test_successful_commit_finishes_despite_cancellation_and_is_never_compensated(
    corpus_writes, monkeypatch, operation,
) -> None:
    env = corpus_writes
    committed, release = asyncio.Event(), asyncio.Event()

    async def execute():
        async with env.factory() as db:
            original_commit = db.commit

            async def paused_after_commit():
                await original_commit()
                committed.set()
                await release.wait()

            monkeypatch.setattr(db, "commit", paused_after_commit)
            await write_document(env, db, operation)

    task = asyncio.create_task(execute())
    try:
        await asyncio.wait_for(committed.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done() and env.services.corpus_lock.locked()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    await assert_sql_documents(env, 2, attachments=int(operation == "upload"))
    assert (await env.services.vectors.status())["indexed_chunks"] == 2
    assert not env.services.vectors.dirty_path.exists()
    if operation == "upload":
        async with env.factory() as db:
            attachment = await db.scalar(select(Attachment))
            assert env.services.files.read(attachment.encrypted_path, "attachments").startswith(b"Article 2")
            assert env.services.files.read(attachment.extracted_path, "extracted").startswith(b"Article 2")


@pytest.mark.parametrize("operation", ["upload", "sync"])
async def test_error_after_sql_commit_keeps_durable_corpus_and_marks_index_uncertain(
    corpus_writes, monkeypatch, operation,
) -> None:
    env = corpus_writes
    async with env.factory() as db:
        original_commit = db.commit

        async def ambiguous_commit():
            await original_commit()
            raise RuntimeError("Fictitious error after SQL commit")

        monkeypatch.setattr(db, "commit", ambiguous_commit)
        with pytest.raises(RuntimeError, match="after SQL commit"):
            await write_document(env, db, operation)
    await assert_sql_documents(env, 2, attachments=int(operation == "upload"))
    assert env.services.vectors.client.count(env.services.vectors.collection, exact=True).count == 2
    assert env.services.vectors.dirty_path.exists()
    assert (await env.services.vectors.status())["ready"] is False
    if operation == "upload":
        assert len(list(env.services.settings.data_dir.rglob("*.enc"))) == 2


async def test_grouped_sync_interruption_records_partial_when_an_import_is_confirmed(corpus_writes, monkeypatch) -> None:
    env = corpus_writes
    started = asyncio.Event()
    original_embed = env.services.ingestor.embeddings.embed
    calls = 0

    async def second_embedding_waits(texts):
        nonlocal calls
        calls += 1
        if calls == 2:
            started.set()
            await asyncio.Event().wait()
        return await original_embed(texts)

    async def source(db, run, errors):
        for identifier in ("second", "third"):
            await env.sync._ingest_document(
                db, run, is_code=True, title="Code fictif", content=f"Article 2\n{identifier}.",
                category="code", source="legifrance", external_id=identifier,
            )

    monkeypatch.setattr(env.services.ingestor.embeddings, "embed", second_embedding_waits)
    monkeypatch.setattr(env.sync, "_sync_codes", source)

    async def execute():
        async with env.factory() as db:
            await env.sync.run(db, await db.get(SyncRun, env.run_id), ["legifrance", "judilibre"])

    task = asyncio.create_task(execute())
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    await assert_sql_documents(env, 2)
    async with env.factory() as db:
        runs = list((await db.scalars(select(SyncRun))).all())
        assert len(runs) == 2
        assert all(run.status == "partial" and run.completed_at is not None for run in runs)
        assert all(run.texts_added == 1 for run in runs)
        assert all("interrompue" in run.errors_json for run in runs)
    assert not env.services.vectors.dirty_path.exists()
    assert (await env.services.vectors.status())["indexed_chunks"] == 2


async def test_cancelled_embedding_thread_finishes_before_shared_reranker_enters() -> None:
    lock = asyncio.Lock()
    embeddings = BGEEmbeddingProvider("BAAI/bge-m3", "a" * 40, model_lock=lock)
    reranker = BGEReranker("BAAI/bge-reranker-v2-m3", "b" * 40, model_lock=lock)
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    calls: list[str] = []

    def paused_encode(texts, **kwargs):
        calls.append("encode-started")
        loop.call_soon_threadsafe(started.set)
        if not release.wait(5):
            raise RuntimeError("Test model worker was not released")
        calls.append("encode-finished")
        return [SimpleNamespace(tolist=lambda: [0.5] * 1024)]

    def compute_score(pairs, **kwargs):
        calls.append("reranker-entered")
        return [0.8]

    # Inject tiny synchronous models; no import, cache or model download.
    embeddings._model = SimpleNamespace(encode=paused_encode)
    reranker._model = SimpleNamespace(compute_score=compute_score)
    first = asyncio.create_task(embeddings.embed(["Import fictif"]))
    second = None
    try:
        await asyncio.wait_for(started.wait(), 2)
        first.cancel()
        second = asyncio.create_task(reranker.rerank(
            "Question fictive", [Evidence(id="S1", title="Fixture", text="Passage fictif")], limit=1,
        ))
        await asyncio.sleep(0)
        assert lock.locked() and not first.done() and not second.done()
        assert calls == ["encode-started"]
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(first, 2)
        result = await asyncio.wait_for(second, 2)
        assert result[0].id == "S1"
        assert calls == ["encode-started", "encode-finished", "reranker-entered"]
    finally:
        release.set()
        await asyncio.gather(first, *([second] if second else []), return_exceptions=True)
