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

from app.cancellation import await_completion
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
    def __init__(
        self, model_name: str, revision: str,
        *, model_lock: asyncio.Lock | None = None,
    ) -> None:
        self.model_name = model_name
        self.revision = _validate_model_revision(revision)
        self.dimension = 1024
        self._model = None
        self._lock = asyncio.Lock()
        self._model_lock = model_lock or asyncio.Lock()

    async def _get_model(self):  # type: ignore[no-untyped-def]
        async with self._lock:
            if self._model is None:
                try:
                    from sentence_transformers import SentenceTransformer
                except ImportError as exc:
                    raise RuntimeError("Installez l'option rag : uv sync --extra rag") from exc
                async with self._model_lock:
                    model_path = await _model_snapshot(self.model_name, self.revision)
                    self._model = await await_completion(asyncio.to_thread(
                        SentenceTransformer, model_path, device="cpu", local_files_only=True
                    ))
                    if self._model.get_sentence_embedding_dimension() != self.dimension:
                        raise RuntimeError("La dimension du modèle BGE ne correspond pas au profil.")
        return self._model

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        model = await self._get_model()
        async with self._model_lock:
            encoded = await await_completion(asyncio.to_thread(
                model.encode,
                list(texts),
                normalize_embeddings=True,
                batch_size=8,
                show_progress_bar=False,
            ))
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
    def __init__(
        self, model_name: str, revision: str,
        *, model_lock: asyncio.Lock | None = None,
    ) -> None:
        self.model_name = model_name
        self.revision = _validate_model_revision(revision)
        self._model = None
        self._lock = asyncio.Lock()
        self._model_lock = model_lock or asyncio.Lock()

    async def _get_model(self):  # type: ignore[no-untyped-def]
        async with self._lock:
            if self._model is None:
                try:
                    from FlagEmbedding import FlagReranker
                except ImportError as exc:
                    raise RuntimeError("Installez l'option rag : uv sync --extra rag") from exc
                async with self._model_lock:
                    model_path = await _model_snapshot(self.model_name, self.revision)
                    self._model = await await_completion(asyncio.to_thread(
                        FlagReranker, model_path, use_fp16=False, devices=["cpu"]
                    ))
        return self._model

    async def rerank(
        self, query: str, evidence: Sequence[Evidence], *, limit: int
    ) -> list[Evidence]:
        if not evidence:
            return []
        model = await self._get_model()
        pairs = [[query, item.text[:6000]] for item in evidence]
        async with self._model_lock:
            scores = await await_completion(asyncio.to_thread(
                model.compute_score, pairs, normalize=True, batch_size=4, max_length=1024
            ))
        if not isinstance(scores, list):
            scores = [scores]
        for item, score in zip(evidence, scores, strict=True):
            item.score = 0.25 * item.score + 0.75 * float(score)
        return sorted(evidence, key=lambda item: item.score, reverse=True)[:limit]


class LocalOpenAICompatibleLLM(LLMProvider):
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        # Ollama est partagé par les modes Flash et approfondi. Une seule
        # génération locale à la fois évite d'arrêter un modèle encore utilisé
        # par une autre requête de cette instance.
        self._ollama_request_lock = asyncio.Lock()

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
        if self.settings.llm_base_url.startswith("mock://"):
            return self._mock(messages)
        if self._uses_ollama_native_api():
            return await self._complete_with_ollama(
                messages, temperature=temperature, thinking=thinking, model=model,
                max_tokens=max_tokens,
            )
        endpoint = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"
        body: dict[str, Any] = {
            "model": model or self.settings.llm_model,
            "messages": list(messages),
            "temperature": temperature,
            "stream": False,
            "max_tokens": min(self.settings.llm_max_tokens, max_tokens) if max_tokens else self.settings.llm_max_tokens,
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
        return parsed.hostname in {
            "127.0.0.1", "localhost", "ollama", "host.docker.internal"
        } and parsed.port == 11434

    async def _complete_with_ollama(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        temperature: float,
        thinking: bool | None,
        model: str | None,
        max_tokens: int | None,
    ) -> str:
        parsed = urlparse(self.settings.llm_base_url)
        endpoint = f"{parsed.scheme}://{parsed.netloc}/api/chat"
        selected_model = model or self.settings.llm_model
        body = {
            "model": selected_model,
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
                "num_predict": min(max_tokens, self.settings.llm_max_tokens) if max_tokens else (
                    self.settings.llm_max_tokens
                    if (self.settings.llm_thinking if thinking is None else thinking)
                    else min(self.settings.llm_max_tokens, 2048)
                ),
            },
        }
        async with self._ollama_request_lock:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                await self._unload_inactive_app_model(client, selected_model, endpoint)
                response = await client.post(endpoint, json=body)
                response.raise_for_status()
                data = response.json()
        return str(data.get("message", {}).get("content") or "")

    async def _unload_inactive_app_model(
        self, client: httpx.AsyncClient, selected_model: str, chat_endpoint: str
    ) -> None:
        """Décharge uniquement l'autre modèle configuré par cette application."""
        app_models = {self.settings.llm_model, self.settings.llm_flash_model}
        if selected_model not in app_models:
            return
        inactive = app_models - {selected_model}
        if not inactive:
            return
        base_url = chat_endpoint.rsplit("/api/chat", 1)[0]
        response = await client.get(f"{base_url}/api/ps")
        response.raise_for_status()
        loaded = {
            str(item.get("name") or item.get("model") or "")
            for item in response.json().get("models", [])
            if isinstance(item, dict)
        }
        for old_model in sorted(inactive & loaded):
            unload = await client.post(
                f"{base_url}/api/generate",
                json={"model": old_model, "prompt": "", "stream": False, "keep_alive": 0},
            )
            unload.raise_for_status()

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


def _validate_model_revision(revision: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        raise ValueError("Une révision Hugging Face exacte (commit de 40 caractères) est requise.")
    return revision.lower()


async def _model_snapshot(model_name: str, revision: str) -> str:
    from huggingface_hub import snapshot_download

    return await asyncio.to_thread(
        snapshot_download,
        repo_id=model_name,
        revision=revision,
        allow_patterns=["*.json", "*.model", "*.txt", "*.safetensors", "*.bin"],
        ignore_patterns=["onnx/*", "assets/*", "imgs/*"],
    )


def build_embedding_provider(
    settings: Settings | None = None, *, model_lock: asyncio.Lock | None = None,
) -> EmbeddingProvider:
    settings = settings or get_settings()
    if settings.embedding_provider.casefold() == "bge-m3":
        return BGEEmbeddingProvider(
            settings.embedding_model, settings.embedding_revision, model_lock=model_lock
        )
    if settings.embedding_provider.casefold() == "hash":
        return HashEmbeddingProvider(settings.embedding_dimension)
    raise ValueError("Fournisseur d'embeddings inconnu ; choisissez bge-m3 ou hash (tests).")


def build_reranker(
    settings: Settings | None = None, *, model_lock: asyncio.Lock | None = None,
) -> Reranker:
    settings = settings or get_settings()
    if settings.embedding_provider.casefold() == "bge-m3":
        return BGEReranker(
            settings.reranker_model, settings.reranker_revision, model_lock=model_lock
        )
    if settings.embedding_provider.casefold() == "hash":
        return LexicalReranker()
    raise ValueError("Fournisseur d'embeddings inconnu ; choisissez bge-m3 ou hash (tests).")
