from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass(slots=True)
class Evidence:
    id: str
    title: str
    text: str
    source_url: str | None = None
    source_type: str = "internal"
    article: str | None = None
    jurisdiction: str | None = None
    decision_number: str | None = None
    decision_date: date | None = None
    score: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


class LLMProvider(ABC):
    @abstractmethod
    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[ToolDefinition] = (),
        temperature: float = 0.1,
        thinking: bool | None = None,
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        raise NotImplementedError

    async def stream(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        temperature: float = 0.1,
        thinking: bool | None = None,
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        yield await self.complete(
            messages, temperature=temperature, thinking=thinking, model=model,
            max_tokens=max_tokens,
        )


class EmbeddingProvider(ABC):
    dimension: int

    @abstractmethod
    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        raise NotImplementedError


class Reranker(ABC):
    @abstractmethod
    async def rerank(
        self, query: str, evidence: Sequence[Evidence], *, limit: int
    ) -> list[Evidence]:
        raise NotImplementedError


class VectorStore(ABC):
    async def delete(self, ids: Sequence[str]) -> None:
        """Annule les écritures d'un document dont la transaction SQL a échoué."""
        raise NotImplementedError

    async def mark_dirty(self) -> None:
        """Bloque la recherche quand l'annulation des vecteurs est impossible."""
        raise NotImplementedError

    @abstractmethod
    async def upsert(self, items: Sequence[tuple[str, list[float], dict[str, Any]]]) -> None:
        raise NotImplementedError

    @abstractmethod
    async def search(
        self, vector: list[float], *, limit: int, filters: dict[str, Any] | None = None
    ) -> list[tuple[str, float]]:
        raise NotImplementedError


class LegalSourceConnector(ABC):
    @abstractmethod
    async def health(self) -> bool:
        raise NotImplementedError


class JobQueue(ABC):
    @abstractmethod
    async def enqueue(self, owner_id: str, kind: str, payload: dict[str, Any]) -> str:
        raise NotImplementedError


class DocumentExtractor(ABC):
    @abstractmethod
    def supports(self, filename: str, content_type: str | None) -> bool:
        raise NotImplementedError

    @abstractmethod
    def extract(self, data: bytes, filename: str) -> str:
        raise NotImplementedError


class TemplateRenderer(ABC):
    @abstractmethod
    def render(self, template: bytes, fields: dict[str, str]) -> bytes:
        raise NotImplementedError
