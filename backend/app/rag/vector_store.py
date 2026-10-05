from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient, models

from app.cancellation import await_completion
from app.providers.interfaces import VectorStore
from app.rag.profile import IndexProfile, atomic_json_write, read_json


class IndexProfileError(RuntimeError):
    """L'index ne peut pas être interrogé avec le profil demandé."""


class QdrantVectorStore(VectorStore):
    def __init__(
        self,
        path: Path,
        dimension: int,
        collection: str | None = None,
        *,
        profile: IndexProfile | None = None,
    ) -> None:
        path.mkdir(parents=True, exist_ok=True)
        self.client = QdrantClient(path=str(path))
        self.path = path
        self.dimension = dimension
        self.profile = profile or IndexProfile("unspecified", "unspecified", "unversioned", dimension)
        if self.profile.dimension != dimension:
            raise ValueError("La dimension du fournisseur diffère du profil d'index.")
        self.collection = collection or self.profile.collection_name
        self.manifest_path = path / "index-manifest.json"
        self.pending_path = path / "index-rebuild.json"
        self.dirty_path = path / "index-dirty.json"
        self._lock = asyncio.Lock()

    async def _run_blocking(self, function: Any, *args: Any, **kwargs: Any) -> Any:
        # A cancelled to_thread() keeps running. Hold the calling lock until
        # the worker finishes so a compensating delete cannot precede upsert.
        return await await_completion(asyncio.to_thread(function, *args, **kwargs))

    async def initialize(self) -> None:
        async with self._lock:
            await self._initialize_locked()

    def _manifest_matches(self, manifest: dict[str, Any]) -> bool:
        return (
            manifest.get("schema_version") == 1
            and manifest.get("profile_id") == self.profile.profile_id
            and manifest.get("profile") == self.profile.as_dict()
            and manifest.get("state") == "ready"
        )

    async def _initialize_locked(self, *, allow_dirty: bool = False) -> None:
        if self.pending_path.exists():
            raise IndexProfileError("Réindexation incomplète : terminez la reconstruction hors ligne.")
        if self.dirty_path.exists() and not allow_dirty:
            raise IndexProfileError("Écriture de corpus incomplète : réindexation hors ligne requise.")
        if self.manifest_path.exists():
            try:
                manifest = read_json(self.manifest_path)
            except (OSError, ValueError) as exc:
                raise IndexProfileError("Manifeste d'index illisible : réindexation requise.") from exc
            if not self._manifest_matches(manifest):
                raise IndexProfileError("Profil d'index incompatible : réindexation hors ligne requise.")
            self.collection = str(manifest.get("collection") or "")
            await self._validate_collection(self.collection)
            return
        collections = await self._run_blocking(self.client.get_collections)
        if collections.collections:
            raise IndexProfileError("Index sans manifeste vérifiable : réindexation hors ligne requise.")
        await self._create_collection(self.collection)
        await self._run_blocking(
            atomic_json_write, self.manifest_path, self._manifest(self.collection, 0)
        )

    def _manifest(self, collection: str, indexed_chunks: int) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "profile_id": self.profile.profile_id,
            "profile": self.profile.as_dict(),
            "collection": collection,
            "state": "ready",
            "indexed_chunks_at_rebuild": indexed_chunks,
        }

    async def _create_collection(self, collection: str) -> None:
        await self._run_blocking(
            self.client.create_collection,
            collection_name=collection,
            vectors_config=models.VectorParams(size=self.dimension, distance=models.Distance.COSINE),
        )

    async def _validate_collection(self, collection: str) -> None:
        if not collection.startswith(self.profile.collection_name):
            raise IndexProfileError("La collection ne correspond pas au profil d'index.")
        if not await self._run_blocking(self.client.collection_exists, collection):
            raise IndexProfileError("Collection d'index absente : réindexation requise.")
        info = await self._run_blocking(self.client.get_collection, collection)
        vectors = info.config.params.vectors
        if not isinstance(vectors, models.VectorParams) or vectors.size != self.dimension:
            raise IndexProfileError("Dimension de la collection incompatible avec le profil.")

    async def status(self) -> dict[str, Any]:
        """Lecture seule ; ne télécharge et ne charge aucun modèle."""
        async with self._lock:
            result: dict[str, Any] = {
                "profile_id": self.profile.profile_id,
                "profile": self.profile.as_dict(),
                "collection": self.collection,
                "indexed_chunks": 0,
                "state": "missing",
                "ready": False,
                "reasons": [],
            }
            if self.pending_path.exists():
                result.update(state="incomplete", reasons=["Réindexation incomplète."])
                return result
            if self.dirty_path.exists():
                result.update(state="incomplete", reasons=["Écriture de corpus incomplète : reconstruction requise."])
                return result
            if not self.manifest_path.exists():
                result["reasons"] = ["Manifeste d'index absent : reconstruction requise."]
                return result
            try:
                manifest = read_json(self.manifest_path)
                if not self._manifest_matches(manifest):
                    result.update(state="mismatch", reasons=["Le profil configuré diffère de l'index."])
                    return result
                collection = str(manifest.get("collection") or "")
                await self._validate_collection(collection)
                count = await self._run_blocking(self.client.count, collection, exact=True)
                result.update(
                    collection=collection, indexed_chunks=count.count,
                    state="ready" if count.count else "empty", ready=count.count > 0,
                )
                if not count.count:
                    result["reasons"] = ["Le corpus indexé est vide."]
            except (OSError, ValueError, IndexProfileError) as exc:
                result.update(state="incomplete", reasons=[str(exc)])
            return result

    async def _upsert_locked(
        self, collection: str, items: Sequence[tuple[str, list[float], dict[str, Any]]]
    ) -> None:
        if any(len(vector) != self.dimension for _, vector, _ in items):
            raise ValueError("Un vecteur ne respecte pas la dimension du profil.")
        points = [models.PointStruct(id=item_id, vector=vector, payload=payload) for item_id, vector, payload in items]
        await self._run_blocking(self.client.upsert, collection_name=collection, points=points, wait=True)

    async def upsert(self, items: Sequence[tuple[str, list[float], dict[str, Any]]]) -> None:
        if not items:
            return
        async with self._lock:
            await self._initialize_locked()
            await self._upsert_locked(self.collection, items)

    async def delete(self, ids: Sequence[str]) -> None:
        if not ids:
            return
        async with self._lock:
            await self._initialize_locked(allow_dirty=True)
            await self._run_blocking(
                self.client.delete, collection_name=self.collection,
                points_selector=models.PointIdsList(points=list(ids)), wait=True,
            )

    async def mark_dirty(self) -> None:
        async with self._lock:
            await self._run_blocking(
                atomic_json_write, self.dirty_path,
                {"schema_version": 1, "profile_id": self.profile.profile_id, "reason": "corpus_write_incomplete"},
            )

    async def search(
        self, vector: list[float], *, limit: int, filters: dict[str, Any] | None = None
    ) -> list[tuple[str, float]]:
        if len(vector) != self.dimension:
            raise ValueError("Le vecteur de recherche ne respecte pas la dimension du profil.")
        query_filter = None
        if filters:
            query_filter = models.Filter(
                must=[
                    models.FieldCondition(key=key, match=models.MatchValue(value=value))
                    for key, value in filters.items()
                ]
            )
        async with self._lock:
            await self._initialize_locked()
            result = await self._run_blocking(
                self.client.query_points,
                collection_name=self.collection,
                query=vector,
                query_filter=query_filter,
                limit=limit,
                with_payload=False,
            )
        return [(str(point.id), float(point.score)) for point in result.points]

    async def begin_rebuild(self) -> str:
        """Prépare un index séparé ; seuls les outils hors ligne appellent cette méthode."""
        async with self._lock:
            collection = f"{self.profile.collection_name}__build_{uuid.uuid4().hex}"
            # Le marqueur précède toute mutation : un arrêt brutal reste détectable.
            await self._run_blocking(
                atomic_json_write, self.pending_path,
                {"schema_version": 1, "profile_id": self.profile.profile_id, "collection": collection},
            )
            await self._create_collection(collection)
            return collection

    async def upsert_rebuild(
        self, collection: str, items: Sequence[tuple[str, list[float], dict[str, Any]]]
    ) -> None:
        async with self._lock:
            self._check_pending(collection)
            if items:
                await self._upsert_locked(collection, items)

    def _check_pending(self, collection: str) -> None:
        pending = read_json(self.pending_path)
        if pending.get("collection") != collection or pending.get("profile_id") != self.profile.profile_id:
            raise IndexProfileError("La reconstruction ne correspond pas au marqueur actif.")

    async def activate_rebuild(self, collection: str, expected_count: int) -> None:
        async with self._lock:
            self._check_pending(collection)
            await self._validate_collection(collection)
            count = await self._run_blocking(self.client.count, collection, exact=True)
            if count.count != expected_count:
                raise IndexProfileError("La reconstruction ne contient pas tous les passages attendus.")
            await self._run_blocking(
                atomic_json_write, self.manifest_path, self._manifest(collection, expected_count)
            )
            self.pending_path.unlink()
            self.dirty_path.unlink(missing_ok=True)
            self.collection = collection

    async def verify_rebuild(self, collection: str, expected_count: int) -> None:
        async with self._lock:
            self._check_pending(collection)
            count = await self._run_blocking(self.client.count, collection, exact=True)
            if count.count != expected_count:
                raise IndexProfileError("La reconstruction ne contient pas tous les passages attendus.")

    async def abort_rebuild(self, collection: str) -> None:
        async with self._lock:
            self._check_pending(collection)
            if await self._run_blocking(self.client.collection_exists, collection):
                await self._run_blocking(self.client.delete_collection, collection)
            self.pending_path.unlink()

    async def close(self) -> None:
        async with self._lock:
            await self._run_blocking(self.client.close)
