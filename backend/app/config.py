from __future__ import annotations

import json
import os
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    pdf_exporter: str = "auto"
    libreoffice_executable: str = "soffice"

    llm_base_url: str = "mock://legal-assistant"
    llm_model: str = "Qwen3.5-9B"
    llm_flash_model: str = "qwen3.5:9b"
    llm_api_key: str = ""
    llm_context_size: int = 32768
    llm_timeout_seconds: float = 180.0
    # 1/3 du contexte de 32K est réservé à la réflexion et à la réponse. C'est
    # un plafond : Ollama arrête la génération dès que le modèle a terminé.
    llm_max_tokens: int = 10922
    llm_thinking: bool = False
    llm_keep_alive: str = "10m"
    llm_reasoning_effort: str = ""
    # Le mode documentaire ne publie que des passages stockés côté serveur.
    # Le mode analyse reste expérimental : une citation valide ne prouve pas
    # la fidélité de l'interprétation produite par le modèle.
    answer_mode: Literal["analysis", "documentary"] = "analysis"

    # Profil de ce déploiement, pas une source juridique ni le statut d'un agent.
    organization_name: str = ""
    organization_unit: str = ""
    organization_domain: str = ""
    public_service_branch: str = ""

    @property
    def institutional_context(self) -> str:
        if not any((self.organization_name, self.organization_unit, self.organization_domain, self.public_service_branch)):
            return ""
        return (
            "Contexte permanent de cette instance : les utilisateurs travaillent pour "
            f"{self.organization_name or 'une organisation non renseignée'}, au sein du "
            f"{self.organization_unit or 'service non renseigné'}, dans le domaine "
            f"{self.organization_domain or 'non renseigné'}, relevant de "
            f"{self.public_service_branch or 'un versant non renseigné'}. "
            "Utilisez ce cadre par défaut pour comprendre les questions et les sigles métier. "
            "Ce profil ne prouve ni le statut individuel d'un agent, ni la reconnaissance "
            "d'un accident imputable au service, ni une règle RH locale. Si la question "
            "désigne une autre organisation ou un autre versant, privilégiez les faits "
            "explicitement donnés et demandez une précision en cas de contradiction. "
            "Ne citez pas ce profil comme fondement juridique."
        )

    @property
    def llm_input_token_budget(self) -> int:
        return max(1, self.llm_context_size - self.llm_max_tokens)

    embedding_provider: str = "hash"
    embedding_model: str = "BAAI/bge-m3"
    embedding_revision: str = ""
    embedding_dimension: int = 1024
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_revision: str = ""
    qdrant_path: Path = Path("./data/qdrant")

    piste_client_id: str = ""
    piste_client_secret: str = ""
    piste_key_id: str = ""
    piste_credentials_file: Path | None = None
    piste_oauth_url: str = "https://oauth.piste.gouv.fr/api/oauth/token"
    legifrance_base_url: str = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app"
    judilibre_base_url: str = "https://api.piste.gouv.fr/cassation/judilibre/v1.0"
    administrative_jurisprudence_base_url: str = "https://opendata.justice-administrative.fr"
    administrative_jurisprudence_months: int = 6
    administrative_jurisprudence_max_per_archive: int = 500
    administrative_jurisprudence_sync_hours: int = 24
    automatic_source_sync: bool = True
    source_sync_hours: int = 24
    historical_administrative_jurisprudence_since: date = date(2007, 1, 1)
    historical_administrative_jurisprudence_max_per_query: int = 500
    historical_administrative_jurisprudence_max_total: int = 10_000

    def model_post_init(self, __context: object) -> None:
        if self.piste_client_id and self.piste_client_secret:
            return
        if self.piste_credentials_file is not None:
            try:
                values = json.loads(self.piste_credentials_file.read_text(encoding="utf-8"))
                client_id = values["client_id"]
                client_secret = values["client_secret"]
                if not isinstance(client_id, str) or not isinstance(client_secret, str):
                    raise ValueError
                if not client_id.strip() or not client_secret.strip():
                    raise ValueError
                self.piste_client_id = client_id.strip()
                self.piste_client_secret = client_secret.strip()
                self.piste_key_id = str(values.get("key_id") or "")
                return
            except (OSError, ValueError, KeyError, TypeError):
                raise ValueError("Le fichier de secrets PISTE est absent ou invalide") from None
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

    @field_validator("piste_credentials_file", mode="before")
    @classmethod
    def empty_secret_path(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("pdf_exporter")
    @classmethod
    def valid_pdf_exporter(cls, value: str) -> str:
        if value not in {"auto", "word", "libreoffice"}:
            raise ValueError("Exporteur PDF attendu : auto, word ou libreoffice")
        return value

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
