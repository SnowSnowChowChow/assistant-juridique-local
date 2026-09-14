from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient, models

from app.providers.interfaces import VectorStore


class QdrantVectorStore(VectorStore):
    def __init__(self, path: Path, dimension: int, collection: str = "legal_chunks") -> None:
        path.mkdir(parents=True, exist_ok=True)
        self.client = QdrantClient(path=str(path))
        self.dimension = dimension
        self.collection = collection
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        async with self._lock:
            exists = await asyncio.to_thread(self.client.collection_exists, self.collection)
            if not exists:
                await asyncio.to_thread(
                    self.client.create_collection,
                    collection_name=self.collection,
                    vectors_config=models.VectorParams(
                        size=self.dimension, distance=models.Distance.COSINE
                    ),
                )

    async def upsert(self, items: Sequence[tuple[str, list[float], dict[str, Any]]]) -> None:
        if not items:
            return
        await self.initialize()
        points = [
            models.PointStruct(id=item_id, vector=vector, payload=payload)
            for item_id, vector, payload in items
        ]
        async with self._lock:
            await asyncio.to_thread(
                self.client.upsert, collection_name=self.collection, points=points, wait=True
            )

    async def search(
        self, vector: list[float], *, limit: int, filters: dict[str, Any] | None = None
    ) -> list[tuple[str, float]]:
        await self.initialize()
        query_filter = None
        if filters:
            query_filter = models.Filter(
                must=[
                    models.FieldCondition(key=key, match=models.MatchValue(value=value))
                    for key, value in filters.items()
                ]
            )
        async with self._lock:
            result = await asyncio.to_thread(
                self.client.query_points,
                collection_name=self.collection,
                query=vector,
                query_filter=query_filter,
                limit=limit,
                with_payload=False,
            )
        return [(str(point.id), float(point.score)) for point in result.points]
