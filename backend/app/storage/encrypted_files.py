from __future__ import annotations

import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import Settings, get_settings

MAGIC = b"AJL1"


class EncryptedFileStore:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.settings.secrets_dir.mkdir(parents=True, exist_ok=True)
        self.key = self._load_or_create_key()

    def _load_or_create_key(self) -> bytes:
        protected_path = self.settings.secrets_dir / "master-key.dpapi"
        raw_path = self.settings.secrets_dir / "master-key.bin"

        if os.name == "nt":
            try:
                import win32crypt  # type: ignore[import-not-found]

                if protected_path.exists():
                    return win32crypt.CryptUnprotectData(
                        protected_path.read_bytes(), None, None, None, 0
                    )[1]
                key = AESGCM.generate_key(bit_length=256)
                protected = win32crypt.CryptProtectData(
                    key, "assistant-juridique", None, None, None, 0
                )
                protected_path.write_bytes(protected)
                return key
            except ImportError:
                pass

        if raw_path.exists():
            return raw_path.read_bytes()
        key = AESGCM.generate_key(bit_length=256)
        raw_path.write_bytes(key)
        try:
            raw_path.chmod(0o600)
        except OSError:
            pass
        return key

    def put(self, namespace: str, data: bytes) -> str:
        if not namespace.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Espace de stockage invalide")
        directory = (self.settings.data_dir / namespace).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{secrets.token_hex(24)}.enc"
        nonce = os.urandom(12)
        path.write_bytes(MAGIC + nonce + AESGCM(self.key).encrypt(nonce, data, namespace.encode()))
        return str(path)

    def read(self, stored_path: str, namespace: str) -> bytes:
        path = Path(stored_path).resolve()
        allowed = (self.settings.data_dir / namespace).resolve()
        if allowed not in path.parents:
            raise ValueError("Chemin de stockage hors périmètre")
        payload = path.read_bytes()
        if not payload.startswith(MAGIC) or len(payload) < 17:
            raise ValueError("Fichier chiffré invalide")
        nonce = payload[4:16]
        return AESGCM(self.key).decrypt(nonce, payload[16:], namespace.encode())

    def delete(self, stored_path: str, namespace: str) -> None:
        path = Path(stored_path).resolve()
        allowed = (self.settings.data_dir / namespace).resolve()
        if allowed not in path.parents:
            raise ValueError("Chemin de stockage hors périmètre")
        path.unlink(missing_ok=True)
