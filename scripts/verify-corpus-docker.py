"""Vérifie la conservation du corpus migré après reconstruction, serveur arrêté.

Exemple : python /app/scripts/verify-corpus-docker.py \
    --source /migration/source.sqlite --confirm-server-stopped

Le volume, le cache et l'environnement sont ceux du profil BGE épinglé.
La sauvegarde source et SQLite cible sont ouverts en lecture seule. Qdrant
n'est ouvert qu'après refus des marqueurs de reconstruction/écriture incomplète ;
son verrou exclusif refuse aussi un stockage déjà utilisé par le serveur.
Aucun modèle BGE/PyTorch n'est chargé. Le JSON de résultat ne contient aucun
texte documentaire, canevas en clair, mot de passe ou clé de chiffrement.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from qdrant_client import QdrantClient, models
from sqlalchemy.engine import make_url

from app.config import get_settings
from app.rag.profile import CHUNK_OVERLAP, CHUNK_SIZE, IndexProfile, read_json

SOURCE_REVISION = "20260915_0002"
ALLOWED_DATA_TABLES = {
    "legal_documents", "legal_versions", "legal_chunks", "legal_chunks_fts",
    "document_templates", "alembic_version", "rag_index_metadata",
}


class VerificationError(RuntimeError):
    """Le code de contrôle est publiable, sans contenu documentaire."""


def require(condition: bool, check: str) -> None:
    if not condition:
        raise VerificationError(check)


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def open_read_only(path: Path, *, snapshot: bool = False) -> sqlite3.Connection:
    require(path.is_file(), "sqlite_file_missing")
    if snapshot:
        wal = Path(str(path) + "-wal")
        require(not wal.exists() or wal.stat().st_size == 0, "source_snapshot_has_separate_wal")
    connection = sqlite3.connect(
        path.as_uri() + ("?mode=ro&immutable=1" if snapshot else "?mode=ro"), uri=True,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    connection.execute("PRAGMA busy_timeout=5000")
    return connection


def rows(connection: sqlite3.Connection, table: str, *, official_only: bool = False) -> list[dict[str, Any]]:
    if official_only and table == "legal_documents":
        sql = "SELECT * FROM legal_documents WHERE is_internal=0 ORDER BY id"
    elif official_only and table == "legal_versions":
        sql = (
            "SELECT v.* FROM legal_versions v JOIN legal_documents d ON d.id=v.document_id "
            "WHERE d.is_internal=0 ORDER BY v.id"
        )
    elif official_only and table == "legal_chunks":
        sql = (
            "SELECT c.* FROM legal_chunks c JOIN legal_versions v ON v.id=c.version_id "
            "JOIN legal_documents d ON d.id=v.document_id WHERE d.is_internal=0 ORDER BY c.id"
        )
    else:
        sql = f"SELECT * FROM {quote(table)} ORDER BY id"
    return [dict(row) for row in connection.execute(sql)]


def fingerprint(values: Sequence[Any]) -> str:
    encoded = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def keyed(values: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result = {str(row["id"]): row for row in values}
    require(len(result) == len(values), "duplicate_sql_ids")
    return result


def reconstructed_content(chunks: Sequence[dict[str, Any]], *, current: bool) -> str:
    ordered = sorted(chunks, key=lambda row: row["ordinal"])
    require(bool(ordered), "version_without_chunks")
    if not current:
        # La source héritée ne stockait pas les séparateurs originaux. C'est
        # précisément le texte conservé et utilisé pour la reprise du corpus.
        return "\n\n".join(row["content"] for row in ordered)
    require([row["ordinal"] for row in ordered] == list(range(len(ordered))), "target_chunk_ordinals")
    parts: list[str] = []
    previous = None
    for row in ordered:
        content = row["content"]
        require(len(content) <= CHUNK_SIZE, "target_chunk_exceeds_profile_limit")
        if (
            previous is not None
            and previous["article"] == row["article"]
            and len(previous["content"]) == CHUNK_SIZE
            and previous["content"][-CHUNK_OVERLAP:] == content[:CHUNK_OVERLAP]
        ):
            content = content[CHUNK_OVERLAP:]
        parts.append(content)
        previous = row
    return "".join(parts)


def check_sqlite(connection: sqlite3.Connection, label: str) -> None:
    integrity = connection.execute("PRAGMA integrity_check").fetchall()
    require(len(integrity) == 1 and integrity[0][0] == "ok", f"{label}_sqlite_integrity")
    require(connection.execute("PRAGMA foreign_key_check").fetchone() is None, f"{label}_foreign_keys")
    revision = [row[0] for row in connection.execute("SELECT version_num FROM alembic_version")]
    require(revision == [SOURCE_REVISION], f"{label}_schema_revision")
    require(connection.execute("PRAGMA query_only").fetchone()[0] == 1, f"{label}_read_only")


def save_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def verify(args: argparse.Namespace) -> dict[str, Any]:
    require(args.confirm_server_stopped, "server_stopped_confirmation_required")
    output = args.output.expanduser().resolve()
    require(Path("/verification").resolve() in output.parents, "output_must_remain_under_verification")
    settings = get_settings()
    url = make_url(settings.database_url)
    require(url.get_backend_name() == "sqlite" and bool(url.database), "sqlite_target_required")
    source_path = args.source.expanduser().resolve()
    target_path = Path(url.database or "").expanduser().resolve()
    require(source_path != target_path, "source_target_must_differ")
    require(target_path.is_relative_to(settings.data_dir), "target_must_be_in_data_volume")

    report: dict[str, Any] = {
        "schema_version": 1,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "scope": "official-corpus-and-templates-only",
        "source_and_target_sql_read_only": True,
        "model_loaded": False,
        "legal_quality_validated": False,
        "state": "running",
        "checks": {},
    }
    source = target = client = None
    started = perf_counter()
    try:
        require(settings.embedding_provider.casefold() == "bge-m3", "semantic_provider_required")
        require(bool(re.fullmatch(r"[0-9a-fA-F]{40}", settings.embedding_revision)), "embedding_revision_not_pinned")
        require(bool(re.fullmatch(r"[0-9a-fA-F]{40}", settings.reranker_revision)), "reranker_revision_not_pinned")
        require(settings.embedding_dimension == 1024, "bge_m3_dimension_mismatch")
        profile = IndexProfile(
            "bge-m3", settings.embedding_model, settings.embedding_revision.lower(), 1024,
        )
        report["profile_id"] = profile.profile_id
        report["checks"]["pinned_configuration"] = True

        qdrant_path = settings.qdrant_path
        require(not (qdrant_path / "index-rebuild.json").exists(), "index_rebuild_still_active")
        require(not (qdrant_path / "index-dirty.json").exists(), "index_requires_recovery")
        require((qdrant_path / "index-manifest.json").is_file(), "index_manifest_missing")
        manifest = read_json(qdrant_path / "index-manifest.json")
        require(
            manifest.get("schema_version") == 1
            and manifest.get("state") == "ready"
            and manifest.get("profile_id") == profile.profile_id
            and manifest.get("profile") == profile.as_dict(),
            "index_manifest_profile_mismatch",
        )

        source = open_read_only(source_path, snapshot=True)
        target = open_read_only(target_path)
        check_sqlite(source, "source")
        check_sqlite(target, "target")
        report["checks"]["sqlite_integrity_foreign_keys_and_schema"] = True
        sql_profile_row = target.execute("SELECT value FROM rag_index_metadata WHERE key='profile'").fetchone()
        require(sql_profile_row is not None, "sql_index_profile_missing")
        require(json.loads(sql_profile_row[0]) == profile.as_dict(), "sql_index_profile_mismatch")
        report["checks"]["sql_and_manifest_profiles"] = True

        source_documents = keyed(rows(source, "legal_documents", official_only=True))
        target_documents = keyed(rows(target, "legal_documents"))
        require(source_documents == target_documents, "document_ids_or_fields_changed")
        source_versions = keyed(rows(source, "legal_versions", official_only=True))
        target_versions = keyed(rows(target, "legal_versions"))
        corrected = 0
        expected_versions: dict[str, dict[str, Any]] = {}
        for identifier, row in source_versions.items():
            expected = dict(row)
            document = source_documents[str(row["document_id"])]
            if document["source"] == "legifrance" and document["category"] == "code":
                if expected["effective_from"] is not None:
                    corrected += 1
                expected["effective_from"] = None
            expected_versions[identifier] = expected
        require(expected_versions == target_versions, "version_ids_or_fields_changed")
        report["counts"] = {
            "documents": len(source_documents), "versions": len(source_versions),
            "corrected_legacy_effective_from": corrected,
        }
        report["fingerprints"] = {
            "documents": fingerprint(list(source_documents.values())),
            "expected_versions": fingerprint(list(expected_versions.values())),
        }
        report["checks"]["document_and_version_ids_and_fields"] = True

        source_chunks = rows(source, "legal_chunks", official_only=True)
        target_chunks = rows(target, "legal_chunks")
        source_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        target_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in source_chunks:
            source_groups[str(row["version_id"])].append(row)
        for row in target_chunks:
            target_groups[str(row["version_id"])].append(row)
        require(set(source_groups) == set(source_versions) == set(target_groups), "chunk_version_coverage")
        content_fingerprints = []
        source_characters = target_characters = 0
        for identifier in sorted(source_versions):
            before = reconstructed_content(source_groups[identifier], current=False)
            after = reconstructed_content(target_groups[identifier], current=True)
            require(before == after, "reconstructed_document_content_changed")
            source_characters += len(before)
            target_characters += len(after)
            content_fingerprints.append((identifier, hashlib.sha256(before.encode("utf-8")).hexdigest()))
        report["counts"].update(
            source_chunks=len(source_chunks), target_chunks=len(target_chunks),
            source_reconstructed_characters=source_characters,
            target_reconstructed_characters=target_characters,
        )
        report["fingerprints"]["reconstructed_contents"] = fingerprint(content_fingerprints)
        report["checks"]["complete_reconstructed_contents"] = True

        sql_chunks = keyed(target_chunks)
        require(all(row["vector_id"] == identifier for identifier, row in sql_chunks.items()), "sql_vector_id_mapping")
        fts_rows = [dict(row) for row in target.execute("SELECT chunk_id,title,article,content FROM legal_chunks_fts")]
        fts_chunks = {str(row["chunk_id"]): row for row in fts_rows}
        require(len(fts_chunks) == len(fts_rows) == len(sql_chunks), "fts_count_or_duplicate_ids")
        require(set(fts_chunks) == set(sql_chunks), "fts_chunk_id_set")
        for identifier, row in sql_chunks.items():
            fts = fts_chunks[identifier]
            require(
                (fts["title"], fts["article"], fts["content"])
                == (row["title"], row["article"] or "", row["content"]),
                "fts_content_mismatch",
            )
        report["counts"]["fts_chunks"] = len(fts_chunks)
        report["checks"]["fts_ids_titles_articles_and_contents"] = True

        private_counts = {}
        for row in target.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            table = row[0]
            if table in ALLOWED_DATA_TABLES or table.startswith(("sqlite_", "legal_chunks_fts_")):
                continue
            private_counts[table] = target.execute(f"SELECT count(*) FROM {quote(table)}").fetchone()[0]
        require(not any(private_counts.values()), "private_target_history_not_empty")
        require("users" in private_counts and "conversations" in private_counts, "private_schema_missing")
        report["private_table_counts"] = private_counts
        report["checks"]["all_private_tables_empty"] = True

        source_templates = keyed(rows(source, "document_templates"))
        target_templates = keyed(rows(target, "document_templates"))
        require(set(source_templates) == set(target_templates), "template_id_set_changed")
        for identifier, original in source_templates.items():
            restored = target_templates[identifier]
            require(
                {key: value for key, value in original.items() if key != "encrypted_path"}
                == {key: value for key, value in restored.items() if key != "encrypted_path"},
                "template_metadata_changed",
            )
        if target_templates:
            key_path = settings.secrets_dir / "master-key.bin"
            require(key_path.is_file(), "linux_master_key_missing")
            key = key_path.read_bytes()
            require(len(key) == 32, "linux_master_key_length")
            for template in target_templates.values():
                encrypted_path = Path(template["encrypted_path"]).resolve()
                require(encrypted_path.is_relative_to(settings.templates_dir), "template_cipher_path_outside_volume")
                ciphertext = encrypted_path.read_bytes()
                require(ciphertext.startswith(b"AJL1") and len(ciphertext) >= 32, "template_cipher_format")
                plaintext = AESGCM(key).decrypt(ciphertext[4:16], ciphertext[16:], b"templates")
                require(hashlib.sha256(plaintext).hexdigest() == template["sha256"], "template_plaintext_sha256")
                del plaintext
            del key
        report["counts"]["templates"] = len(target_templates)
        report["checks"]["template_metadata_and_linux_decryption_hash"] = True

        collection = manifest.get("collection")
        require(isinstance(collection, str) and collection.startswith(profile.collection_name), "qdrant_collection_profile")
        # Aucune initialise()/upsert()/delete() : uniquement lecture de la
        # collection existante, avec verrou exclusif géré par QdrantClient.
        client = QdrantClient(path=str(qdrant_path))
        info = client.get_collection(collection)
        vectors_config = info.config.params.vectors
        require(
            isinstance(vectors_config, models.VectorParams)
            and vectors_config.size == profile.dimension
            and vectors_config.distance == models.Distance.COSINE,
            "qdrant_vector_configuration",
        )
        vector_count = client.count(collection, exact=True).count
        require(vector_count == len(sql_chunks), "qdrant_sql_count_mismatch")
        require(manifest.get("indexed_chunks_at_rebuild") == len(sql_chunks), "manifest_rebuild_count_mismatch")
        point_ids: set[str] = set()
        offset = None
        while True:
            points, next_offset = client.scroll(
                collection_name=collection, limit=1000, offset=offset,
                with_payload=True, with_vectors=False,
            )
            for point in points:
                identifier = str(point.id)
                require(identifier not in point_ids, "qdrant_duplicate_point_ids")
                require(identifier in sql_chunks, "qdrant_orphan_point_id")
                point_ids.add(identifier)
                sql_chunk = sql_chunks[identifier]
                version = target_versions[str(sql_chunk["version_id"])]
                document = target_documents[str(version["document_id"])]
                payload = point.payload or {}
                require(
                    payload.get("version_id") == version["id"]
                    and payload.get("document_id") == document["id"]
                    and payload.get("source") == document["source"],
                    "qdrant_reference_payload_mismatch",
                )
            if next_offset is None:
                break
            require(next_offset != offset, "qdrant_scroll_did_not_advance")
            offset = next_offset
        require(point_ids == set(sql_chunks), "qdrant_sql_id_set_mismatch")
        require(client.count(collection, exact=True).count == vector_count, "qdrant_count_changed_during_verification")
        require(read_json(qdrant_path / "index-manifest.json") == manifest, "manifest_changed_during_verification")
        require(not (qdrant_path / "index-rebuild.json").exists(), "index_rebuild_started_during_verification")
        require(not (qdrant_path / "index-dirty.json").exists(), "index_became_dirty_during_verification")
        report["counts"]["qdrant_vectors"] = vector_count
        report["fingerprints"]["sql_fts_and_qdrant_chunk_ids"] = fingerprint(sorted(point_ids))
        report["checks"]["qdrant_configuration_counts_ids_and_payload_references"] = True
        report["state"] = "verified"
    except Exception as exc:
        report.update(state="failed", error_type=type(exc).__name__)
        if isinstance(exc, VerificationError):
            report["failed_check"] = str(exc)
        raise
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        report["seconds"] = round(perf_counter() - started, 3)
        try:
            save_report(output, report)
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                if target is not None:
                    target.close()
                if source is not None:
                    source.close()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("/migration/source.sqlite"))
    parser.add_argument("--output", type=Path, default=Path("/verification/corpus-verification.json"))
    parser.add_argument("--confirm-server-stopped", action="store_true",
                        help="Confirmer que le serveur du volume cible est arrêté ; garde obligatoire.")
    try:
        report = verify(parser.parse_args())
    except Exception as exc:
        diagnostic = {"state": "failed", "error_type": type(exc).__name__}
        if isinstance(exc, VerificationError):
            diagnostic["failed_check"] = str(exc)
        print(json.dumps(diagnostic), file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps({"state": report["state"], "counts": report["counts"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
