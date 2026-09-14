from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import Settings, get_settings
from app.providers.interfaces import (
    EmbeddingProvider,
    Evidence,
    LLMProvider,
    Reranker,
    ToolDefinition,
)


class HashEmbeddingProvider(EmbeddingProvider):
    """Embedding local déterministe pour tests et démarrage hors ligne.

    BGE-M3 est utilisé quand LEGAL_EMBEDDING_PROVIDER=bge-m3. Ce fournisseur ne
    prétend pas offrir la même qualité ; il permet seulement un premier lancement
    sans téléchargement implicite de modèle.
    """

    def __init__(self, dimension: int = 1024) -> None:
        self.dimension = dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        normalized = re.sub(r"\s+", " ", text.casefold()).strip()
        vector = [0.0] * self.dimension
        tokens = re.findall(r"[\wÀ-ÿ'-]+", normalized)
        features = tokens + [
            normalized[index : index + 3] for index in range(max(0, len(normalized) - 2))
        ]
        for feature in features:
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            position = int.from_bytes(digest[:4], "little") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[position] += sign
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]


class BGEEmbeddingProvider(EmbeddingProvider):
    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self.dimension = 1024
        self._model = None
        self._lock = asyncio.Lock()

    async def _get_model(self):  # type: ignore[no-untyped-def]
        async with self._lock:
            if self._model is None:
                try:
                    from sentence_transformers import SentenceTransformer
                except ImportError as exc:
                    raise RuntimeError("Installez l'option rag : uv sync --extra rag") from exc
                self._model = await asyncio.to_thread(
                    SentenceTransformer, self.model_name, device="cpu"
                )
        return self._model

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        model = await self._get_model()
        encoded = await asyncio.to_thread(
            model.encode,
            list(texts),
            normalize_embeddings=True,
            batch_size=8,
            show_progress_bar=False,
        )
        return [row.tolist() for row in encoded]


class LexicalReranker(Reranker):
    async def rerank(
        self, query: str, evidence: Sequence[Evidence], *, limit: int
    ) -> list[Evidence]:
        terms = set(re.findall(r"[\wÀ-ÿ'-]{3,}", query.casefold()))
        for item in evidence:
            words = set(re.findall(r"[\wÀ-ÿ'-]{3,}", item.text.casefold()))
            overlap = len(terms & words) / max(1, len(terms))
            item.score = 0.65 * item.score + 0.35 * overlap
        return sorted(evidence, key=lambda item: item.score, reverse=True)[:limit]


class BGEReranker(Reranker):
    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None
        self._lock = asyncio.Lock()

    async def _get_model(self):  # type: ignore[no-untyped-def]
        async with self._lock:
            if self._model is None:
                try:
                    from FlagEmbedding import FlagReranker
                except ImportError as exc:
                    raise RuntimeError("Installez l'option rag : uv sync --extra rag") from exc
                self._model = await asyncio.to_thread(
                    FlagReranker, self.model_name, use_fp16=False, devices=["cpu"]
                )
        return self._model

    async def rerank(
        self, query: str, evidence: Sequence[Evidence], *, limit: int
    ) -> list[Evidence]:
        if not evidence:
            return []
        model = await self._get_model()
        pairs = [[query, item.text[:6000]] for item in evidence]
        scores = await asyncio.to_thread(model.compute_score, pairs, normalize=True)
        if not isinstance(scores, list):
            scores = [scores]
        for item, score in zip(evidence, scores, strict=True):
            item.score = 0.25 * item.score + 0.75 * float(score)
        return sorted(evidence, key=lambda item: item.score, reverse=True)[:limit]


class LocalOpenAICompatibleLLM(LLMProvider):
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[ToolDefinition] = (),
        temperature: float = 0.1,
        thinking: bool | None = None,
    ) -> str:
        if self.settings.llm_base_url.startswith("mock://"):
            return self._mock(messages)
        if self._uses_ollama_native_api():
            return await self._complete_with_ollama(
                messages, temperature=temperature, thinking=thinking
            )
        endpoint = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"
        body: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": list(messages),
            "temperature": temperature,
            "stream": False,
            "max_tokens": self.settings.llm_max_tokens,
            "chat_template_kwargs": {
                "enable_thinking": self.settings.llm_thinking if thinking is None else thinking
            },
        }
        if self.settings.llm_reasoning_effort:
            body["reasoning_effort"] = self.settings.llm_reasoning_effort
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in tools
            ]
            body["tool_choice"] = "auto"
        async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
            response = await client.post(endpoint, headers=headers, json=body)
            response.raise_for_status()
            data = response.json()
        message = data["choices"][0]["message"]
        if message.get("tool_calls"):
            return json.dumps({"tool_calls": message["tool_calls"]}, ensure_ascii=False)
        return str(message.get("content") or "")

    def _uses_ollama_native_api(self) -> bool:
        """L'API OpenAI d'Ollama ne désactive pas le reasoning de certains Qwen GGUF."""
        parsed = urlparse(self.settings.llm_base_url)
        return parsed.hostname in {"127.0.0.1", "localhost"} and parsed.port == 11434

    async def _complete_with_ollama(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        temperature: float,
        thinking: bool | None,
    ) -> str:
        parsed = urlparse(self.settings.llm_base_url)
        endpoint = f"{parsed.scheme}://{parsed.netloc}/api/chat"
        body = {
            "model": self.settings.llm_model,
            "messages": list(messages),
            "stream": False,
            "think": self.settings.llm_thinking if thinking is None else thinking,
            # Cette valeur par requête prend le pas sur OLLAMA_KEEP_ALIVE et
            # ne concerne donc que l'assistant juridique.
            "keep_alive": self.settings.llm_keep_alive,
            "options": {
                "temperature": temperature,
                "num_ctx": self.settings.llm_context_size,
                # Le mode rapide conserve une réponse confortable, sans autoriser
                # une génération interminable pour une question courante.
                "num_predict": (
                    self.settings.llm_max_tokens
                    if (self.settings.llm_thinking if thinking is None else thinking)
                    else min(self.settings.llm_max_tokens, 4096)
                ),
            },
        }
        async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
            response = await client.post(endpoint, json=body)
            response.raise_for_status()
            data = response.json()
        return str(data.get("message", {}).get("content") or "")

    def _mock(self, messages: Sequence[dict[str, Any]]) -> str:
        prompt = str(messages[-1].get("content", ""))
        keys = re.findall(r"\[(S\d+)\]", prompt)
        citation = f" [{keys[0]}]" if keys else ""
        return (
            "## Règle de droit\n\n"
            "Mode de démonstration local : aucune conclusion juridique définitive ne peut être "
            f"tirée sans validation des sources.{citation}\n\n"
            "## Textes et jurisprudence\n\n"
            f"Les sources récupérées sont présentées dans le volet dédié.{citation}\n\n"
            "## Analyse et application\n\n"
            "Le serveur Qwen n'est pas encore configuré. Le pipeline de recherche, la traçabilité "
            "et le contrôle des citations sont néanmoins actifs.\n\n"
            "## Incertitudes\n\nJe ne dispose pas d'une source suffisamment fiable pour confirmer "
            "davantage ce point.\n\n## Conclusion\n\nConfigurez llama.cpp pour obtenir une analyse locale complète."
        )


def build_embedding_provider(settings: Settings | None = None) -> EmbeddingProvider:
    settings = settings or get_settings()
    if settings.embedding_provider.casefold() == "bge-m3":
        return BGEEmbeddingProvider(settings.embedding_model)
    return HashEmbeddingProvider(settings.embedding_dimension)


def build_reranker(settings: Settings | None = None) -> Reranker:
    settings = settings or get_settings()
    if settings.embedding_provider.casefold() == "bge-m3":
        return BGEReranker(settings.reranker_model)
    return LexicalReranker()
