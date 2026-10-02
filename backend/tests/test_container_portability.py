from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import httpx
import respx
from pydantic import ValidationError

from app.config import Settings
from app.documents.word import LibreOfficePdfExporter, WordPdfExporter, build_pdf_exporter
from app.providers.local import LocalOpenAICompatibleLLM


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["ollama", "host.docker.internal"])
@respx.mock
async def test_container_ollama_keeps_context_and_thinking_options(tmp_path: Path, host: str) -> None:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        llm_base_url=f"http://{host}:11434/v1",
        llm_model="qwen3.5:9b",
        llm_flash_model="qwen3.5:9b",
        llm_context_size=32768,
        llm_max_tokens=256,
    )
    route = respx.post(f"http://{host}:11434/api/chat").mock(
        return_value=httpx.Response(200, json={"message": {"content": "ok"}})
    )
    answer = await LocalOpenAICompatibleLLM(settings).complete(
        [{"role": "user", "content": "Bonjour"}], thinking=False, max_tokens=64
    )
    assert answer == "ok"
    payload = json.loads(route.calls[0].request.content)
    assert payload["think"] is False
    assert payload["options"]["num_ctx"] == 32768
    assert payload["options"]["num_predict"] == 64


def test_piste_secret_file_loads_credentials_without_windows_dpapi(tmp_path: Path) -> None:
    secret = tmp_path / "piste.json"
    secret.write_text(json.dumps({"client_id": "client-example", "client_secret": "secret-example"}))
    settings = Settings(_env_file=None, data_dir=tmp_path, piste_credentials_file=secret)
    assert settings.piste_client_id == "client-example"
    assert settings.piste_client_secret == "secret-example"


@pytest.mark.parametrize("payload", ["broken", "{}", '{"client_id":"x","client_secret":null}'])
def test_invalid_piste_secret_file_fails_with_sanitized_message(tmp_path: Path, payload: str) -> None:
    secret = tmp_path / "piste.json"
    secret.write_text(payload)
    with pytest.raises(ValidationError, match="Le fichier de secrets PISTE est absent ou invalide"):
        Settings(_env_file=None, data_dir=tmp_path, piste_credentials_file=secret)


def test_blank_piste_secret_path_keeps_local_start_optional(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path, piste_credentials_file="")
    assert settings.piste_credentials_file is None


def test_pdf_exporter_auto_preserves_windows_and_selects_linux(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path, pdf_exporter="auto")
    expected = WordPdfExporter if os.name == "nt" else LibreOfficePdfExporter
    assert isinstance(build_pdf_exporter(settings), expected)


def test_libreoffice_uses_isolated_profile_and_reads_actual_pdf(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.documents.word.shutil.which", lambda _: "/usr/bin/soffice")
    commands: list[list[str]] = []

    def convert(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        commands.append(command)
        assert kwargs["timeout"] == 12
        assert "--headless" in command
        assert any(item.startswith("-env:UserInstallation=file:") for item in command)
        source = Path(command[-1])
        assert source.read_bytes() == b"example-docx"
        source.with_suffix(".pdf").write_bytes(b"%PDF-1.7\nexample")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("app.documents.word.subprocess.run", convert)
    exporter = LibreOfficePdfExporter()
    assert exporter.export(b"example-docx", tmp_path, 12).startswith(b"%PDF-")
    assert len(commands) == 1
    assert not list(tmp_path.glob("libreoffice-job-*"))


def test_libreoffice_rejects_missing_output_without_leaking_document_text(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.documents.word.shutil.which", lambda _: "/usr/bin/soffice")
    monkeypatch.setattr(
        "app.documents.word.subprocess.run",
        lambda command, **_: subprocess.CompletedProcess(command, 1, stderr=b"private document"),
    )
    with pytest.raises(RuntimeError, match="LibreOffice n'a produit aucun PDF") as exc:
        LibreOfficePdfExporter().export(b"example-docx", tmp_path)
    assert "private document" not in str(exc.value)


@pytest.mark.asyncio
async def test_disabled_automatic_source_sync_never_opens_database(monkeypatch) -> None:
    import asyncio

    import app.main as main

    monkeypatch.setattr(main.settings, "automatic_source_sync", False)

    def unexpected_database():
        raise AssertionError("La synchronisation désactivée ne doit pas ouvrir la base")

    monkeypatch.setattr(main, "SessionLocal", unexpected_database)
    await main.automatic_administrative_sync(asyncio.Event())
