"""Reprise sélective sur une base Docker neuve, sans clés Windows ni historique privé.

Le schéma est initialisé par l'application existante. Le corpus est recopié, pas
resynchronisé : l'index vectoriel doit ensuite être reconstruit explicitement.
Les dates ``effective_from`` des codes Légifrance sont remises à NULL, car leur
ancien import renseignait la date du téléchargement et non l'entrée en vigueur.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import sqlite3
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SOURCE_REVISION = "20260915_0002"
CORPUS_TABLES = ("legal_documents", "legal_versions", "legal_chunks")
TEMPLATE_TABLE = "document_templates"
MAGIC = b"AJL1"


class MigrationError(ValueError):
    """Une validation échoue ; le message ne contient aucun contenu utilisateur."""


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _open_source(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise MigrationError("La sauvegarde source est absente")
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise MigrationError("La source doit être une sauvegarde cohérente sans WAL séparé")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in connection.execute(f"PRAGMA table_info({_quote(table)})")]


def _tables(connection: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        if not row[0].startswith(("sqlite_", "legal_chunks_fts_"))
        and row[0] != "alembic_version"
    ]


def _assert_empty(connection: sqlite3.Connection) -> None:
    for table in _tables(connection):
        if connection.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0]:
            raise MigrationError("La destination contient déjà des données ; reprise refusée")


def _assert_destination_files_empty(data_dir: Path, target: Path) -> None:
    allowed = {target, Path(str(target) + "-wal"), Path(str(target) + "-shm")}
    if data_dir.exists():
        for path in data_dir.rglob("*"):
            if path.is_symlink():
                raise MigrationError("La destination contient un lien ; reprise refusée")
            if path.is_file() and path not in allowed:
                raise MigrationError("Le volume destination contient déjà des fichiers")


def _source_rows(source: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    if table == "legal_documents":
        query = "SELECT * FROM legal_documents WHERE is_internal=0 ORDER BY id"
    elif table == "legal_versions":
        query = (
            "SELECT v.* FROM legal_versions v JOIN legal_documents d ON d.id=v.document_id "
            "WHERE d.is_internal=0 ORDER BY v.id"
        )
    elif table == "legal_chunks":
        query = (
            "SELECT c.* FROM legal_chunks c JOIN legal_versions v ON v.id=c.version_id "
            "JOIN legal_documents d ON d.id=v.document_id WHERE d.is_internal=0 ORDER BY c.id"
        )
    else:
        query = "SELECT * FROM document_templates ORDER BY id"
    return [dict(row) for row in source.execute(query)]


def _fingerprint(rows: Sequence[dict[str, Any]], columns: Sequence[str]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        value = json.dumps([row[column] for column in columns], ensure_ascii=False, separators=(",", ":"))
        digest.update(value.encode("utf-8") + b"\n")
    return digest.hexdigest()


def _exclusive_write(path: Path, payload: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _validate_source(source: sqlite3.Connection) -> None:
    if _columns(source, "alembic_version") != ["version_num"]:
        raise MigrationError("La révision Alembic de la source est absente")
    revisions = [row[0] for row in source.execute("SELECT version_num FROM alembic_version")]
    if revisions != [SOURCE_REVISION] or "response_seconds" not in _columns(source, "messages"):
        raise MigrationError("Le schéma source ne correspond pas à la révision attendue")
    if source.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise MigrationError("La sauvegarde source ne passe pas le contrôle SQLite")
    if source.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise MigrationError("La source contient des relations incohérentes")


def migrate_corpus(
    source_path: Path,
    target_path: Path,
    data_dir: Path,
    template_paths: Sequence[Path],
) -> dict[str, Any]:
    """Copie transactionnelle vers un schéma déjà initialisé et intégralement vide."""
    source_path, target_path, data_dir = source_path.resolve(), target_path.resolve(), data_dir.resolve()
    if source_path == target_path or not target_path.is_relative_to(data_dir):
        raise MigrationError("La source et la destination doivent être distinctes et la cible dans son volume")
    _assert_destination_files_empty(data_dir, target_path)
    if not target_path.is_file():
        raise MigrationError("Le schéma cible doit être initialisé avant la reprise")

    created_files: list[Path] = []
    source = _open_source(source_path)
    target = sqlite3.connect(target_path.as_uri() + "?mode=rw", uri=True, isolation_level=None)
    target.row_factory = sqlite3.Row
    target.execute("PRAGMA foreign_keys=ON")
    target.execute("PRAGMA busy_timeout=5000")
    try:
        _validate_source(source)
        _assert_empty(target)
        columns = {table: _columns(source, table) for table in (*CORPUS_TABLES, TEMPLATE_TABLE)}
        for table, names in columns.items():
            if not names or set(names) != set(_columns(target, table)):
                raise MigrationError("Le schéma cible ne correspond pas aux tables à reprendre")
        if _columns(target, "legal_chunks_fts") != ["chunk_id", "title", "article", "content"]:
            raise MigrationError("Le schéma FTS cible est absent ou incompatible")
        if "response_seconds" not in _columns(target, "messages"):
            raise MigrationError("Le schéma des messages cible est incompatible")
        if _columns(target, "alembic_version"):
            revisions = [row[0] for row in target.execute("SELECT version_num FROM alembic_version")]
            if revisions and revisions != [SOURCE_REVISION]:
                raise MigrationError("La révision cible est incompatible")

        rows = {table: _source_rows(source, table) for table in (*CORPUS_TABLES, TEMPLATE_TABLE)}
        raw_templates: dict[str, bytes] = {}
        for template_path in template_paths:
            payload = template_path.read_bytes()
            raw_templates[hashlib.sha256(payload).hexdigest()] = payload
        for row in rows[TEMPLATE_TABLE]:
            if row["sha256"] not in raw_templates:
                raise MigrationError("Un canevas original correspondant exactement à son SHA256 manque")
            try:
                mapping = json.loads(row["field_mapping_json"])
            except (TypeError, ValueError):
                raise MigrationError("Un mapping de canevas source est invalide") from None
            if not isinstance(mapping, dict):
                raise MigrationError("Un mapping de canevas source est invalide")

        original_hashes = {
            table: _fingerprint(table_rows, [name for name in columns[table] if name != "encrypted_path"])
            for table, table_rows in rows.items()
        }
        code_ids = {
            row["id"] for row in rows["legal_documents"]
            if row["source"] == "legifrance" and row["category"] == "code"
        }
        corrected = 0
        for row in rows["legal_versions"]:
            if row["document_id"] in code_ids and row["effective_from"] is not None:
                row["effective_from"] = None
                corrected += 1

        target.execute("BEGIN IMMEDIATE")
        _assert_empty(target)
        for table in CORPUS_TABLES:
            names = columns[table]
            sql = f"INSERT INTO {_quote(table)} ({','.join(map(_quote, names))}) VALUES ({','.join('?' for _ in names)})"
            target.executemany(sql, [tuple(row[name] for name in names) for row in rows[table]])

        if rows[TEMPLATE_TABLE]:
            secrets_dir, templates_dir = data_dir / "secrets", data_dir / "templates"
            secrets_dir.mkdir(parents=True, exist_ok=True)
            templates_dir.mkdir(parents=True, exist_ok=True)
            key = AESGCM.generate_key(bit_length=256)
            key_path = secrets_dir / "master-key.bin"
            _exclusive_write(key_path, key)
            created_files.append(key_path)
            for row in rows[TEMPLATE_TABLE]:
                path = templates_dir / f"{secrets.token_hex(24)}.enc"
                nonce = os.urandom(12)
                payload = raw_templates[row["sha256"]]
                ciphertext = MAGIC + nonce + AESGCM(key).encrypt(nonce, payload, b"templates")
                _exclusive_write(path, ciphertext)
                created_files.append(path)
                row["encrypted_path"] = str(path)
                # Vérifie immédiatement le fichier réellement écrit, sans sortie de contenu.
                stored = path.read_bytes()
                restored = AESGCM(key).decrypt(stored[4:16], stored[16:], b"templates")
                if hashlib.sha256(restored).hexdigest() != row["sha256"]:
                    raise MigrationError("Le contrôle du canevas réimporté a échoué")
            names = columns[TEMPLATE_TABLE]
            sql = f"INSERT INTO document_templates ({','.join(map(_quote, names))}) VALUES ({','.join('?' for _ in names)})"
            target.executemany(sql, [tuple(row[name] for name in names) for row in rows[TEMPLATE_TABLE]])

        target.execute(
            "INSERT INTO legal_chunks_fts(chunk_id,title,article,content) "
            "SELECT id,title,COALESCE(article,''),content FROM legal_chunks"
        )
        fingerprints, counts = {}, {}
        for table, table_rows in rows.items():
            actual = [dict(row) for row in target.execute(f"SELECT * FROM {_quote(table)} ORDER BY id")]
            names = [name for name in columns[table] if name != "encrypted_path"]
            expected_hash, actual_hash = _fingerprint(table_rows, names), _fingerprint(actual, names)
            if len(actual) != len(table_rows) or expected_hash != actual_hash:
                raise MigrationError("Les comptages ou empreintes du corpus repris diffèrent")
            counts[table] = {"source": len(table_rows), "target": len(actual)}
            fingerprints[table] = {
                "source_sha256": original_hashes[table],
                "expected_target_sha256": expected_hash,
                "target_sha256": actual_hash,
            }
        if target.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise MigrationError("La destination contient des relations incohérentes")
        if target.execute("SELECT COUNT(*) FROM legal_chunks_fts").fetchone()[0] != len(rows["legal_chunks"]):
            raise MigrationError("Le comptage FTS ne correspond pas aux passages repris")
        for table in _tables(target):
            if table not in (*CORPUS_TABLES, TEMPLATE_TABLE, "legal_chunks_fts"):
                if target.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0]:
                    raise MigrationError("La destination contient un historique non prévu")
        target.execute("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        target.execute("DELETE FROM alembic_version")
        target.execute("INSERT INTO alembic_version(version_num) VALUES (?)", (SOURCE_REVISION,))
        report = {
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "scope": "official-corpus-and-templates-only",
            "schema_revision": SOURCE_REVISION,
            "counts": counts,
            "fingerprints": fingerprints,
            "corrected_effective_from_count": corrected,
            "effective_from_correction_reason": "legacy code import used retrieval date, not verified effective date",
            "foreign_key_violations": 0,
            "private_history_copied": False,
            "windows_keys_copied": False,
            "reindex_required": True,
            "target_index_profile_id": None,
        }
        manifest = data_dir / "migration-manifest.json"
        _exclusive_write(manifest, (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        created_files.append(manifest)
        target.execute("COMMIT")
        return report
    except BaseException:
        if target.in_transaction:
            target.execute("ROLLBACK")
        for path in reversed(created_files):
            path.unlink(missing_ok=True)
        raise
    finally:
        source.close()
        target.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--template", type=Path, action="append", default=[])
    args = parser.parse_args()

    from sqlalchemy.engine import make_url

    from app.config import get_settings

    settings = get_settings()
    url = make_url(settings.database_url)
    target, data_dir, source = args.target.resolve(), args.data_dir.resolve(), args.source.resolve()
    if (
        url.drivername != "sqlite+aiosqlite"
        or not url.database
        or Path(url.database).resolve() != target
        or settings.data_dir != data_dir
        or target == source
        or not target.is_relative_to(data_dir)
    ):
        raise MigrationError("La configuration de l'application ne désigne pas exactement la destination")
    _assert_destination_files_empty(data_dir, target)
    if target.exists():
        existing = sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)
        try:
            _assert_empty(existing)
        finally:
            existing.close()

    # Aucun worker, connecteur réseau ou service de génération n'est démarré.
    from app.storage.database import close_database, initialize_database

    async def initialize() -> None:
        try:
            await initialize_database()
        finally:
            await close_database()

    asyncio.run(initialize())
    report = migrate_corpus(source, target, data_dir, args.template)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
