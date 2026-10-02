from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
import respx

from app.config import Settings
from app.legal_sources.piste import LegifranceConnector, PisteClient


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


@pytest.mark.asyncio
@respx.mock
async def test_legifrance_searches_and_extracts_administrative_jurisprudence(tmp_path) -> None:  # type: ignore[no-untyped-def]
    respx.post("https://oauth.piste.gouv.fr/api/oauth/token").mock(
        return_value=httpx.Response(200, json={"access_token": "token", "expires_in": 3600})
    )
    base = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app"
    search = respx.post(f"{base}/search").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"id": "CETATEXT000018007179", "title": "CE, 3 septembre 2007"}]},
        )
    )
    respx.post(f"{base}/consult/juri").mock(
        return_value=httpx.Response(
            200,
            json={"texte": "<p>Une présence effective suffisante est nécessaire pour apprécier la valeur professionnelle.</p>" * 8},
        )
    )
    connector = LegifranceConnector(PisteClient(piste_settings(tmp_path)))

    results = await connector.search_administrative_jurisprudence(
        "fonction publique notation", since=date(2007, 1, 1), page_size=50
    )
    text_id = connector.administrative_result_id(results[0])
    decision = await connector.get_administrative_decision(text_id or "")

    assert text_id == "CETATEXT000018007179"
    assert connector.administrative_result_title(results[0], text_id or "") == "CE, 3 septembre 2007"
    assert "présence effective suffisante" in connector.extract_administrative_content(decision)
    assert json.loads(search.calls[0].request.content)["fond"] == "CETAT"
