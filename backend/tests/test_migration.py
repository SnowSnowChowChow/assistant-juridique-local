from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.migration import SOURCE_REVISION, MigrationError, migrate_corpus
from app.storage.database import Base
from app.storage.models import (
    Conversation,
    DocumentTemplate,
    Job,
    LegalChunk,
    LegalDocument,
    LegalVersion,
    Message,
    User,
)


def schema(path: Path) -> None:
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE VIRTUAL TABLE legal_chunks_fts USING fts5("
                "chunk_id UNINDEXED,title,article,content,tokenize='unicode61 remove_diacritics 2')"
            ))
            connection.execute(text("CREATE TABLE alembic_version(version_num VARCHAR(32) PRIMARY KEY)"))
            connection.execute(text("INSERT INTO alembic_version VALUES (:revision)"), {"revision": SOURCE_REVISION})
    finally:
        engine.dispose()


@pytest.fixture
def migration_files(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    source = tmp_path / "source.sqlite"
    data_dir = tmp_path / "destination"
    data_dir.mkdir()
    target = data_dir / "legal_assistant.db"
    raw = tmp_path / "canevas.docx"
    raw.write_bytes(b"synthetic-docx-fixture")
    schema(source)
    schema(target)
    engine = create_engine(f"sqlite:///{source.as_posix()}")
    try:
        with Session(engine) as db:
            for identifier, source_name, category, internal in (
                ("code", "legifrance", "code", False),
                ("case", "judilibre", "jurisprudence", False),
                ("internal", "manual", "note", True),
            ):
                db.add(LegalDocument(id=identifier, title=identifier, category=category,
                                     source=source_name, is_internal=internal))
                db.flush()
                db.add(LegalVersion(id=f"v-{identifier}", document_id=identifier,
                                    effective_from=date(2026, 9, 14),
                                    content_hash=hashlib.sha256(identifier.encode()).hexdigest()))
                db.flush()
                db.add(LegalChunk(id=f"c-{identifier}", version_id=f"v-{identifier}",
                                  title=identifier, content=f"content-{identifier}", ordinal=0,
                                  vector_id=f"c-{identifier}"))
            db.add(DocumentTemplate(id="template", name="Fixture", version="2",
                                    sha256=hashlib.sha256(raw.read_bytes()).hexdigest(),
                                    encrypted_path=r"C:\old\data\templates\fixture.enc",
                                    field_mapping_json='{"body":"BODY"}', active=True))
            db.add(User(id="old-user", username="fixture-user", display_name="Fixture",
                        password_hash="synthetic-fixture", role="admin"))
            db.flush()
            db.add(Conversation(id="old-conversation", owner_id="old-user", title="PRIVATE_SENTINEL"))
            db.flush()
            db.add(Message(id="old-message", conversation_id="old-conversation", role="user",
                           content="PRIVATE_SENTINEL"))
            db.add(Job(id="old-job", owner_id="old-user", kind="answer", status="queued", payload_json="{}"))
            db.commit()
    finally:
        engine.dispose()
    return source, target, data_dir, raw


def test_selective_migration_preserves_official_content_and_reencrypts_template(migration_files) -> None:
    source, target, data_dir, raw = migration_files
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    report = migrate_corpus(source, target, data_dir, [raw])
    assert report["counts"]["legal_documents"] == {"source": 2, "target": 2}
    assert report["counts"]["legal_versions"]["target"] == 2
    assert report["counts"]["legal_chunks"]["target"] == 2
    assert report["corrected_effective_from_count"] == 1
    assert report["reindex_required"] is True
    assert report["windows_keys_copied"] is False
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
    for fingerprint in report["fingerprints"].values():
        assert fingerprint["target_sha256"] == fingerprint["expected_target_sha256"]
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT id FROM legal_documents ORDER BY id").fetchall() == [("case",), ("code",)]
        assert db.execute("SELECT effective_from FROM legal_versions WHERE id='v-code'").fetchone()[0] is None
        assert db.execute("SELECT effective_from FROM legal_versions WHERE id='v-case'").fetchone()[0] == "2026-09-14"
        assert db.execute("SELECT id,content,vector_id FROM legal_chunks WHERE id='c-code'").fetchone() == (
            "c-code", "content-code", "c-code"
        )
        assert db.execute("SELECT COUNT(*) FROM legal_chunks_fts").fetchone()[0] == 2
        for table in ("users", "conversations", "messages", "jobs", "sessions", "attachments", "generated_documents"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        template = db.execute("SELECT id,name,version,field_mapping_json,encrypted_path FROM document_templates").fetchone()
        assert template[:4] == ("template", "Fixture", "2", '{"body":"BODY"}')
        encrypted = Path(template[4]).read_bytes()
        key = (data_dir / "secrets/master-key.bin").read_bytes()
        assert AESGCM(key).decrypt(encrypted[4:16], encrypted[16:], b"templates") == raw.read_bytes()
    manifest = (data_dir / "migration-manifest.json").read_text(encoding="utf-8")
    assert json.loads(manifest) == report
    assert "PRIVATE_SENTINEL" not in manifest
    assert not (data_dir / "secrets/master-key.dpapi").exists()


def test_migration_refuses_existing_user_and_leaves_target_unchanged(migration_files) -> None:
    source, target, data_dir, raw = migration_files
    engine = create_engine(f"sqlite:///{target.as_posix()}")
    try:
        with Session(engine) as db:
            db.add(User(username="existing", display_name="Existing", password_hash="fixture"))
            db.commit()
    finally:
        engine.dispose()
    previous = target.read_bytes()
    with pytest.raises(MigrationError, match="contient déjà des données"):
        migrate_corpus(source, target, data_dir, [raw])
    assert target.read_bytes() == previous
    assert not (data_dir / "secrets").exists()


def test_migration_refuses_wrong_template_without_partial_copy(migration_files) -> None:
    source, target, data_dir, raw = migration_files
    raw.write_bytes(b"wrong-template")
    with pytest.raises(MigrationError, match="SHA256 manque"):
        migrate_corpus(source, target, data_dir, [raw])
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT COUNT(*) FROM legal_documents").fetchone()[0] == 0
    assert not (data_dir / "secrets").exists()


def test_migration_rolls_back_and_removes_new_encrypted_files_on_write_error(migration_files, monkeypatch) -> None:
    import app.migration as migration

    source, target, data_dir, raw = migration_files
    original_write = migration._exclusive_write

    def fail_manifest(path: Path, payload: bytes) -> None:
        if path.name == "migration-manifest.json":
            raise OSError("fixture-write-failure")
        original_write(path, payload)

    monkeypatch.setattr(migration, "_exclusive_write", fail_manifest)
    with pytest.raises(OSError, match="fixture-write-failure"):
        migrate_corpus(source, target, data_dir, [raw])
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT COUNT(*) FROM legal_documents").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM document_templates").fetchone()[0] == 0
    assert not list(data_dir.rglob("*.enc"))
    assert not (data_dir / "secrets/master-key.bin").exists()
    assert not (data_dir / "migration-manifest.json").exists()


def test_migration_refuses_snapshot_with_wal_and_existing_key(migration_files) -> None:
    source, target, data_dir, raw = migration_files
    Path(str(source) + "-wal").write_bytes(b"unmerged-wal")
    with pytest.raises(MigrationError, match="sans WAL séparé"):
        migrate_corpus(source, target, data_dir, [raw])
    Path(str(source) + "-wal").unlink()
    (data_dir / "secrets").mkdir()
    (data_dir / "secrets/master-key.bin").write_bytes(b"existing-key")
    with pytest.raises(MigrationError, match="contient déjà des fichiers"):
        migrate_corpus(source, target, data_dir, [raw])
    assert (data_dir / "secrets/master-key.bin").read_bytes() == b"existing-key"


def test_cli_initializes_empty_schema_without_starting_application(migration_files, tmp_path: Path) -> None:
    source, _, _, raw = migration_files
    destination = tmp_path / "cli-destination"
    target = destination / "legal_assistant.db"
    environment = dict(os.environ)
    environment["LEGAL_DATA_DIR"] = str(destination)
    environment["LEGAL_DATABASE_URL"] = f"sqlite+aiosqlite:///{target.as_posix()}"
    environment["LEGAL_PISTE_CREDENTIALS_FILE"] = ""
    result = subprocess.run(
        [sys.executable, "-B", "-m", "app.migration", "--source", str(source),
         "--target", str(target), "--data-dir", str(destination), "--template", str(raw)],
        env=environment, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["counts"]["legal_documents"]["target"] == 2
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == SOURCE_REVISION
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
