from __future__ import annotations

import httpx
import pytest
import respx

from app.config import Settings
from app.legal_sources.piste import PisteClient


def piste_settings(tmp_path) -> Settings:  # type: ignore[no-untyped-def]
    return Settings(
        data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'piste.db').as_posix()}",
        qdrant_path=tmp_path / "qdrant",
        piste_client_id="client-test",
        piste_client_secret="secret-test",
        piste_key_id="key-test",
    )


@pytest.mark.asyncio
@respx.mock
async def test_piste_refreshes_token_once_after_unauthorized(tmp_path) -> None:  # type: ignore[no-untyped-def]
    tokens = respx.post("https://oauth.piste.gouv.fr/api/oauth/token").mock(
        side_effect=[
            httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600}),
            httpx.Response(200, json={"access_token": "token-2", "expires_in": 3600}),
        ]
    )
    endpoint = respx.get("https://api.piste.gouv.fr/dila/legifrance/lf-engine-app/test").mock(
        side_effect=[httpx.Response(401), httpx.Response(200, json={"status": "ok"})]
    )
    payload = await PisteClient(piste_settings(tmp_path)).request(
        "GET", "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app/test"
    )
    assert payload == {"status": "ok"}
    assert tokens.call_count == 2
    assert endpoint.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_piste_accepts_plain_text_health_response(tmp_path) -> None:  # type: ignore[no-untyped-def]
    respx.post("https://oauth.piste.gouv.fr/api/oauth/token").mock(
        return_value=httpx.Response(200, json={"access_token": "token", "expires_in": 3600})
    )
    respx.get("https://api.piste.gouv.fr/dila/legifrance/lf-engine-app/search/ping").mock(
        return_value=httpx.Response(200, text="pong", headers={"content-type": "text/plain"})
    )
    payload = await PisteClient(piste_settings(tmp_path)).request(
        "GET", "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app/search/ping"
    )
    assert payload == "pong"
