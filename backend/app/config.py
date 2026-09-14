from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"), env_prefix="LEGAL_", extra="ignore"
    )

    app_name: str = "Assistant juridique local"
    env: str = "development"
    api_prefix: str = "/api/v1"
    data_dir: Path = Path("./data")
    database_url: str = "sqlite+aiosqlite:///./data/legal_assistant.db"
    frontend_dist: Path = Path("./frontend/dist")
    allowed_origins: list[str] = Field(
        default_factory=lambda: ["https://localhost", "http://localhost:5173"]
    )
    cookie_secure: bool = False
    session_hours: int = 8
    temp_retention_days: int = 7
    max_upload_mb: int = 50
    malware_scanner: str = "defender"
    defender_timeout_seconds: int = 90

    llm_base_url: str = "mock://legal-assistant"
    llm_model: str = "Qwen3.5-9B"
    llm_api_key: str = ""
    llm_context_size: int = 32768
    llm_timeout_seconds: float = 180.0
    # 1/3 du contexte de 32K est réservé à la réflexion et à la réponse. C'est
    # un plafond : Ollama arrête la génération dès que le modèle a terminé.
    llm_max_tokens: int = 10922
    llm_thinking: bool = False
    llm_keep_alive: str = "10m"
    llm_reasoning_effort: str = ""

    @property
    def llm_input_token_budget(self) -> int:
        return max(1, self.llm_context_size - self.llm_max_tokens)

    embedding_provider: str = "hash"
    embedding_model: str = "BAAI/bge-m3"
    embedding_dimension: int = 1024
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    qdrant_path: Path = Path("./data/qdrant")

    piste_client_id: str = ""
    piste_client_secret: str = ""
    piste_key_id: str = ""
    piste_oauth_url: str = "https://oauth.piste.gouv.fr/api/oauth/token"
    legifrance_base_url: str = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app"
    judilibre_base_url: str = "https://api.piste.gouv.fr/cassation/judilibre/v1.0"

    def model_post_init(self, __context: object) -> None:
        if self.piste_client_id and self.piste_client_secret:
            return
        protected = self.secrets_dir / "piste.dpapi"
        if os.name != "nt" or not protected.exists():
            return
        try:
            import win32crypt  # type: ignore[import-not-found]

            raw = win32crypt.CryptUnprotectData(protected.read_bytes(), None, None, None, 0)[1]
            values = json.loads(raw.decode("utf-8"))
            self.piste_client_id = str(values.get("client_id") or "")
            self.piste_client_secret = str(values.get("client_secret") or "")
            self.piste_key_id = str(values.get("key_id") or "")
        except Exception:
            # L'état prêt expose piste_configured=false sans révéler le détail du secret.
            return

    @field_validator("data_dir", "frontend_dist", "qdrant_path", mode="after")
    @classmethod
    def resolve_path(cls, value: Path) -> Path:
        return value.expanduser().resolve()

    @property
    def attachments_dir(self) -> Path:
        return self.data_dir / "attachments"

    @property
    def generated_dir(self) -> Path:
        return self.data_dir / "generated"

    @property
    def templates_dir(self) -> Path:
        return self.data_dir / "templates"

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"


@lru_cache
def get_settings() -> Settings:
    return Settings()
