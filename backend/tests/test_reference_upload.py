from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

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
from app.legal_sources.sync import INITIAL_CODES, LegalSyncService
from app.providers.local import HashEmbeddingProvider
from app.rag.ingestion import LegalIngestor
from app.storage.database import Base, build_engine
from app.storage.encrypted_files import EncryptedFileStore
from app.storage.models import (
    Attachment,
    AuditEvent,
    LegalChunk,
    LegalDocument,
    LegalVersion,
    SyncRun,
    User,
)


class MemoryVectors:
    def __init__(self, corpus_lock: asyncio.Lock) -> None:
        self.items: dict[str, object] = {}
        self.corpus_lock = corpus_lock
        self.dirty = False

    async def upsert(self, items) -> None:
        assert self.corpus_lock.locked(), "Le verrou doit couvrir l'écriture et le commit"
        self.items.update({identifier: (vector, payload) for identifier, vector, payload in items})

    async def delete(self, identifiers) -> None:
        for identifier in identifiers:
            self.items.pop(identifier, None)

    async def mark_dirty(self) -> None:
        self.dirty = True


@pytest.fixture
async def reference_environment(tmp_path: Path):
    settings = Settings(
        _env_file=None, data_dir=tmp_path / "files", env="test", malware_scanner="disabled",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        piste_client_id="", piste_client_secret="", automatic_source_sync=False,
    )
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.execute(text(
            "CREATE VIRTUAL TABLE legal_chunks_fts USING fts5("
            "chunk_id UNINDEXED,title,article,content,tokenize='unicode61 remove_diacritics 2')"
        ))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        user = User(username="reference-fixture", display_name="Fixture", password_hash="fixture", role="admin")
        db.add(user)
        await db.commit()
    lock = asyncio.Lock()
    vectors = MemoryVectors(lock)
    embeddings = HashEmbeddingProvider()
    services = SimpleNamespace(
        settings=settings, files=EncryptedFileStore(settings), extractors=ExtractorRegistry(),
        scanner=DisabledMalwareScanner(), corpus_lock=lock,
        ingestor=LegalIngestor(embeddings, vectors, corpus_lock=lock), vectors=vectors,
    )
    try:
        yield factory, services, SimpleNamespace(user=user)
    finally:
        await engine.dispose()


def reference_file() -> UploadFile:
    return UploadFile(
        file=io.BytesIO(b"Article 1\nLa procedure utilisee dans ce test est fictive.\n"),
        filename="reference-fixture.txt", headers=Headers({"content-type": "text/plain"}),
    )


@pytest.mark.asyncio
async def test_reference_upload_is_committed_and_visible_in_new_database_session(reference_environment) -> None:
    factory, services, context = reference_environment
    async with factory() as db:
        original_commit = db.commit
        original_flush = db.flush

        async def flush_with_lock(objects=None) -> None:
            assert services.corpus_lock.locked(), "Acquérir le verrou avant la première écriture SQLite"
            await original_flush(objects)

        async def commit_with_lock() -> None:
            assert services.corpus_lock.locked()
            await original_commit()

        db.commit = commit_with_lock
        db.flush = flush_with_lock
        result = await upload_document(
            file=reference_file(), category="reference", conversation_id=None,
            context=context, db=db, services=services,
        )
    async with factory() as fresh_db:
        attachment = await fresh_db.get(Attachment, result.id)
        assert attachment is not None
        assert attachment.category == "reference"
        assert services.files.read(attachment.encrypted_path, "attachments").startswith(b"Article 1")
        assert services.files.read(attachment.extracted_path, "extracted").startswith(b"Article 1")
        assert await fresh_db.scalar(select(func.count()).select_from(LegalDocument)) == 1
        assert await fresh_db.scalar(select(func.count()).select_from(AuditEvent)) == 1
        assert await fresh_db.scalar(text("SELECT COUNT(*) FROM legal_chunks_fts")) == 1
    assert len(services.vectors.items) == 1


@pytest.mark.asyncio
async def test_reference_embedding_failure_rolls_back_and_removes_encrypted_files(reference_environment, monkeypatch) -> None:
    factory, services, context = reference_environment

    async def fail_embedding(texts):
        raise RuntimeError("fixture-embedding-failure")

    monkeypatch.setattr(services.ingestor.embeddings, "embed", fail_embedding)
    async with factory() as db:
        with pytest.raises(RuntimeError, match="fixture-embedding-failure"):
            await upload_document(
                file=reference_file(), category="reference", conversation_id=None,
                context=context, db=db, services=services,
            )
    async with factory() as fresh_db:
        assert await fresh_db.scalar(select(func.count()).select_from(Attachment)) == 0
        assert await fresh_db.scalar(select(func.count()).select_from(LegalDocument)) == 0
        assert await fresh_db.scalar(select(func.count()).select_from(AuditEvent)) == 0
    assert not list(services.settings.data_dir.rglob("*.enc"))
    assert services.vectors.items == {}


@pytest.mark.parametrize("operation", ["upload", "new_code", "modified_code", "administrative_decision"])
async def test_other_sql_writer_can_commit_while_embedding_is_waiting(reference_environment, monkeypatch, operation) -> None:
    """Le calcul est suspendu ; une vraie seconde connexion doit pouvoir écrire.

    Le cas administratif comporte un SyncRun dirty avant la prélecture. Le
    cas d'upload protège aussi contre le flush prématuré de la pièce jointe.
    """
    factory, services, context = reference_environment
    before_versions = 0
    if operation == "modified_code":
        async with services.corpus_lock, factory() as seed:
            await services.ingestor.ingest(
                seed, title="Code fictif", content="Ancienne version fictive.", category="code",
                source="legifrance", external_id="LEGITEXT-fixture",
            )
            await seed.commit()
        before_versions = 1
    entered = asyncio.Event()
    release = asyncio.Event()
    original_embed = services.ingestor.embeddings.embed

    async def waiting_embed(texts):
        assert services.corpus_lock.locked()
        entered.set()
        await release.wait()
        return await original_embed(texts)

    monkeypatch.setattr(services.ingestor.embeddings, "embed", waiting_embed)
    source_service = LegalSyncService(services.ingestor, PisteClient(services.settings))
    sync_id = None
    expected_documents = 1
    expected_versions = before_versions + 1
    if operation == "new_code":
        codes = [{"id": f"LEGITEXT-{index}", "title": name} for index, name in enumerate(sorted(INITIAL_CODES))]
        source_service.legifrance.list_codes = AsyncMock(return_value=codes)
        source_service.legifrance.get_code = AsyncMock(return_value={"text": "fixture"})
        source_service.legifrance.flatten_code = lambda _: "Article 1\nNouveau code officiel fictif."
        expected_documents = expected_versions = len(codes)
    elif operation == "administrative_decision":
        decision = SimpleNamespace(
            title="Décision fictive", content="Motifs et dispositif intégralement fictifs.",
            source_url="https://example.invalid/fixture.zip", external_id="decision-fixture",
            number="fixture-number", decision_date=None,
        )
        source_service.justice_administrative.recent_archives = AsyncMock(return_value=["fixture.zip"])
        source_service.justice_administrative.decisions_from_archive = AsyncMock(return_value=[decision])

    async with factory() as source_db:
        if operation != "upload":
            sync_run = SyncRun(source="justice_administrative" if operation == "administrative_decision" else "legifrance")
            source_db.add(sync_run)
            await source_db.commit()
            sync_id = sync_run.id

        async def perform_operation():
            if operation == "upload":
                return await upload_document(file=reference_file(), category="reference", conversation_id=None,
                                             context=context, db=source_db, services=services)
            if operation == "modified_code":
                async with services.corpus_lock:
                    await source_service._ingest_document(
                        source_db, sync_run, is_code=True, title="Code fictif", content="Nouvelle version fictive.",
                        category="code", source="legifrance", external_id="LEGITEXT-fixture",
                    )
            else:
                await source_service.run(source_db, sync_run, [sync_run.source])

        task = asyncio.create_task(perform_operation())
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            async with factory() as other:
                assert await other.scalar(text("PRAGMA journal_mode")) == "wal"
                # Échouer vite si le calcul a conservé le verrou d'écriture.
                await other.execute(text("PRAGMA busy_timeout=50"))
                assert await other.scalar(select(func.count()).select_from(LegalVersion)) == before_versions
                assert await other.scalar(select(func.count()).select_from(Attachment)) == 0
                if operation == "administrative_decision":
                    stored_run = await other.get(SyncRun, sync_id)
                    assert stored_run.cases_analyzed == 0, "Les prélectures ne doivent pas autoflush SyncRun"
                other.add(User(username="concurrent-fixture", display_name="Concurrent", password_hash="fixture"))
                await asyncio.wait_for(other.commit(), timeout=1)
        finally:
            release.set()
            await asyncio.wait_for(task, timeout=5)
    async with factory() as fresh:
        assert await fresh.scalar(select(func.count()).select_from(User)) == 2
        assert await fresh.scalar(select(func.count()).select_from(LegalDocument)) == expected_documents
        assert await fresh.scalar(select(func.count()).select_from(LegalVersion)) == expected_versions
        chunks = list((await fresh.scalars(select(LegalChunk))).all())
        assert await fresh.scalar(text("SELECT count(*) FROM legal_chunks_fts")) == len(chunks)
        assert {row.id for row in chunks} == set(services.vectors.items)
        assert all(row.vector_id == row.id for row in chunks)
        for row in chunks:
            vector, payload = services.vectors.items[row.id]
            assert payload["version_id"] == row.version_id
            version = await fresh.get(LegalVersion, row.version_id)
            assert payload["document_id"] == version.document_id
        if operation == "administrative_decision":
            run = await fresh.get(SyncRun, sync_id)
            assert run.cases_analyzed == 1 and run.cases_added == 1 and run.status == "complete"
        elif operation == "modified_code":
            run = await fresh.get(SyncRun, sync_id)
            assert run.texts_modified == 1 and run.texts_added == 0


async def test_interactive_embedding_runs_between_import_batches(reference_environment) -> None:
    factory, services, _context = reference_environment
    model_lock = asyncio.Lock()
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    interactive_waiting = asyncio.Event()
    calls: list[str] = []
    batch_sizes: list[int] = []

    async with factory() as db:
        class SharedModelEmbeddings:
            dimension = 8

            async def embed(self, texts):
                interactive = texts == ["interactive-fixture"]
                if interactive:
                    interactive_waiting.set()
                async with model_lock:
                    if interactive:
                        # Le corpus préparé est encore uniquement en mémoire.
                        assert not db.new and not db.dirty
                        calls.append("interactive")
                    else:
                        batch_sizes.append(len(texts))
                        if not first_started.is_set():
                            first_started.set()
                            await release_first.wait()
                        calls.append("import")
                    return [[1.0] + [0.0] * 7 for _ in texts]

        embeddings = SharedModelEmbeddings()
        ingestor = LegalIngestor(embeddings, services.vectors, corpus_lock=services.corpus_lock)

        async def import_long_document():
            async with services.corpus_lock:
                result = await ingestor.ingest(
                    db, title="Longue référence fictive", content="X" * 180000,
                    category="note", source="fixture", external_id="long-fixture",
                )
                await db.commit()
                return result

        import_task = asyncio.create_task(import_long_document())
        interactive_task = None
        try:
            await asyncio.wait_for(first_started.wait(), timeout=2)
            interactive_task = asyncio.create_task(embeddings.embed(["interactive-fixture"]))
            await asyncio.wait_for(interactive_waiting.wait(), timeout=1)
            release_first.set()
            await asyncio.wait_for(interactive_task, timeout=1)
        finally:
            release_first.set()
            result = await asyncio.wait_for(import_task, timeout=5)
            if interactive_task is not None:
                await interactive_task
    assert len(batch_sizes) > 1 and max(batch_sizes) <= 8
    assert calls[0] == "import" and calls[1] == "interactive" and calls[-1] == "import"
    async with factory() as fresh:
        assert await fresh.scalar(select(func.count()).select_from(LegalChunk)) == result.chunks_added
        assert await fresh.scalar(text("SELECT count(*) FROM legal_chunks_fts")) == result.chunks_added
        assert set(result.chunk_ids) == set(services.vectors.items)


@pytest.mark.asyncio
async def test_reference_commit_failure_marks_uncertain_index_and_keeps_files(reference_environment, monkeypatch) -> None:
    factory, services, context = reference_environment
    async with factory() as db:
        async def fail_commit() -> None:
            assert services.corpus_lock.locked()
            raise RuntimeError("fixture-commit-failure")

        monkeypatch.setattr(db, "commit", fail_commit)
        with pytest.raises(RuntimeError, match="fixture-commit-failure"):
            await upload_document(
                file=reference_file(), category="reference", conversation_id=None,
                context=context, db=db, services=services,
            )
    async with factory() as fresh_db:
        assert await fresh_db.scalar(select(func.count()).select_from(Attachment)) == 0
        assert await fresh_db.scalar(select(func.count()).select_from(LegalDocument)) == 0
    assert len(list(services.settings.data_dir.rglob("*.enc"))) == 2
    assert len(services.vectors.items) == 1
    assert services.vectors.dirty is True


@pytest.mark.asyncio
async def test_second_encrypted_write_failure_removes_first_file(reference_environment, monkeypatch) -> None:
    factory, services, context = reference_environment
    original_put = services.files.put

    def fail_extracted(namespace: str, data: bytes) -> str:
        if namespace == "extracted":
            raise OSError("fixture-extracted-write-failure")
        return original_put(namespace, data)

    monkeypatch.setattr(services.files, "put", fail_extracted)
    async with factory() as db:
        with pytest.raises(OSError, match="fixture-extracted-write-failure"):
            await upload_document(
                file=reference_file(), category="reference", conversation_id=None,
                context=context, db=db, services=services,
            )
    async with factory() as fresh_db:
        assert await fresh_db.scalar(select(func.count()).select_from(Attachment)) == 0
    assert not list(services.settings.data_dir.rglob("*.enc"))
