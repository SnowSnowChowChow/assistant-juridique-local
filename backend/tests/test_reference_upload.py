from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.datastructures import Headers

from app.api.documents import upload_document
from app.config import Settings
from app.documents import ExtractorRegistry
from app.documents.malware import DisabledMalwareScanner
from app.providers.local import HashEmbeddingProvider
from app.rag.ingestion import LegalIngestor
from app.storage.database import Base
from app.storage.encrypted_files import EncryptedFileStore
from app.storage.models import Attachment, AuditEvent, LegalDocument, User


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
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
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
    settings = Settings(_env_file=None, data_dir=tmp_path / "files", env="test", malware_scanner="disabled")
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


@pytest.mark.asyncio
async def test_reference_commit_failure_removes_vectors_and_encrypted_files(reference_environment, monkeypatch) -> None:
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
    assert not list(services.settings.data_dir.rglob("*.enc"))
    assert services.vectors.items == {}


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
