from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

CHUNK_SIZE = 6000
CHUNK_OVERLAP = 200
CHUNKER_VERSION = "legal-v2"


@dataclass(frozen=True, slots=True)
class IndexProfile:
    """Identité complète d'un espace de recherche, y compris son découpage."""

    provider: str
    model: str
    revision: str
    dimension: int
    normalization: str = "l2-v1"
    chunker_version: str = CHUNKER_VERSION
    chunk_size: int = CHUNK_SIZE
    chunk_overlap: int = CHUNK_OVERLAP

    def __post_init__(self) -> None:
        if self.dimension < 1 or not 0 <= self.chunk_overlap < self.chunk_size:
            raise ValueError("Profil d'index invalide : dimension ou découpage.")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def profile_id(self) -> str:
        encoded = json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @property
    def collection_name(self) -> str:
        return f"legal_chunks_{self.profile_id[:24]}"


def profile_for_provider(provider: Any, settings: Any) -> IndexProfile:
    """Profil commun au serveur et à l'outil de reconstruction hors ligne."""
    semantic = settings.embedding_provider.casefold() == "bge-m3"
    return IndexProfile(
        provider=settings.embedding_provider.casefold(),
        model=settings.embedding_model if semantic else "hash-blake2b-features",
        revision=settings.embedding_revision.lower() if semantic else "1",
        dimension=provider.dimension,
    )


def atomic_json_write(path: Path, value: dict[str, Any]) -> None:
    """Le manifeste publié est toujours soit l'ancien, soit le nouveau entier."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("Le manifeste d'index doit être un objet JSON.")
    return value
