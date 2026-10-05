from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
from conftest import csrf
from fastapi.testclient import TestClient

from app.services import get_services


def test_sources_configuration_is_separate_from_successful_checks(client: TestClient, admin, monkeypatch) -> None:
    services = get_services()
    monkeypatch.setattr(services.settings, "piste_client_id", "configured-client")
    monkeypatch.setattr(services.settings, "piste_client_secret", "private-example")
    monkeypatch.setattr(services.piste, "authentication", {
        "validated": False, "checked_at": None, "last_success_at": None, "error": None,
    })
    monkeypatch.setattr(services.piste, "_source_checks", {})
    response = client.get("/api/v1/admin/sources")
    assert response.status_code == 200
    payload = response.json()
    assert payload["authentication"]["configured"] is True
    assert payload["authentication"]["validated"] is False
    judicial = next(item for item in payload["sources"] if item["id"] == "judilibre")
    assert judicial["connection"]["validated"] is None
    assert "private-example" not in response.text


def test_source_checks_require_csrf_and_keep_individual_failures(client: TestClient, admin, monkeypatch) -> None:
    services = get_services()
    monkeypatch.setattr(services.settings, "piste_client_id", "configured-client")
    monkeypatch.setattr(services.settings, "piste_client_secret", "private-example")
    monkeypatch.setattr(services.piste, "_source_checks", {})
    monkeypatch.setattr(services.piste, "authentication", {
        "validated": True, "checked_at": None, "last_success_at": None, "error": None,
    })
    monkeypatch.setattr(services.sync, "administrative_connection", dict(services.sync.administrative_connection))

    async def check() -> None:
        services.piste._record_access("legifrance")
        request = httpx.Request("GET", "https://api.piste.gouv.fr/cassation/judilibre/v1.0/search")
        response = httpx.Response(403, request=request, text="private-example")
        services.piste._record_access("judilibre", httpx.HTTPStatusError("private-example", request=request, response=response))
        services.sync._record_administrative_access()

    check_mock = AsyncMock(side_effect=check)
    monkeypatch.setattr(services.sync, "check_connections", check_mock)
    assert client.post("/api/v1/admin/sources/check").status_code == 403
    assert check_mock.call_count == 0
    response = client.post("/api/v1/admin/sources/check", headers=csrf(client))
    assert response.status_code == 200
    rows = {item["id"]: item for item in response.json()["sources"]}
    assert rows["legifrance"]["connection"]["validated"] is True
    assert rows["judilibre"]["connection"]["validated"] is False
    assert rows["justice_administrative"]["connection"]["validated"] is True
    assert rows["historical_administrative"]["automatic"] is False
    assert "private-example" not in response.text


def test_admin_corpus_reports_profile_and_does_not_claim_hash_is_semantic(client: TestClient, admin) -> None:
    response = client.get("/api/v1/admin/corpus")
    assert response.status_code == 200
    payload = response.json()
    assert payload["documents"] >= 0
    assert payload["indexed_chunks"] >= 0
    assert payload["profile_id"]
    assert payload["index"]["profile"]["provider"] == "hash"
    assert payload["semantic_ready"] is False
    health = client.get("/api/v1/health/ready").json()
    assert health["status"] == "not_ready"
    assert health["semantic_ready"] is False
