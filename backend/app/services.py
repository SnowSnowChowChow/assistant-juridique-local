from __future__ import annotations

import asyncio
from functools import lru_cache

from app.config import get_settings
from app.documents import (
    ExtractorRegistry,
    OpenXmlTemplateRenderer,
    build_malware_scanner,
    build_pdf_exporter,
)
from app.legal_sources import LegalSyncService, PisteClient
from app.orchestration.agent import LegalAgent
from app.providers.local import LocalOpenAICompatibleLLM, build_embedding_provider, build_reranker
from app.rag import HybridRetriever, LegalIngestor, QdrantVectorStore
from app.rag.profile import profile_for_provider
from app.storage.encrypted_files import EncryptedFileStore


class ServiceContainer:
    def __init__(self) -> None:
        settings = get_settings()
        self.settings = settings
        self.files = EncryptedFileStore(settings)
        self.extractors = ExtractorRegistry()
        self.scanner = build_malware_scanner(settings)
        self.model_lock = asyncio.Lock()
        self.corpus_lock = asyncio.Lock()
        self.embeddings = build_embedding_provider(settings, model_lock=self.model_lock)
        self.reranker = build_reranker(settings, model_lock=self.model_lock)
        self.index_profile = profile_for_provider(self.embeddings, settings)
        self.vectors = QdrantVectorStore(
            settings.qdrant_path, self.embeddings.dimension, profile=self.index_profile
        )
        self.retriever = HybridRetriever(self.embeddings, self.vectors, self.reranker)
        self.ingestor = LegalIngestor(self.embeddings, self.vectors, corpus_lock=self.corpus_lock)
        self.piste = PisteClient(settings)
        self.sync = LegalSyncService(self.ingestor, self.piste)
        self.llm = LocalOpenAICompatibleLLM(settings)
        self.agent = LegalAgent(self.llm, self.retriever, self.files)
        self.templates = OpenXmlTemplateRenderer()
        self.pdf = build_pdf_exporter(settings)
        self.word_lock = asyncio.Lock()


@lru_cache
def get_services() -> ServiceContainer:
    return ServiceContainer()
