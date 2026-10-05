from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_DATA = Path(tempfile.mkdtemp(prefix="assistant-juridique-tests-"))
database_path = (TEST_DATA / "test.db").as_posix()
os.environ["LEGAL_ENV"] = "test"
os.environ["LEGAL_DATA_DIR"] = str(TEST_DATA)
os.environ["LEGAL_DATABASE_URL"] = f"sqlite+aiosqlite:///{database_path}"
os.environ["LEGAL_QDRANT_PATH"] = str(TEST_DATA / "qdrant")
os.environ["LEGAL_FRONTEND_DIST"] = str(TEST_DATA / "missing-frontend")
os.environ["LEGAL_LLM_BASE_URL"] = "mock://tests"
os.environ["LEGAL_EMBEDDING_PROVIDER"] = "hash"
os.environ["LEGAL_COOKIE_SECURE"] = "false"
os.environ["LEGAL_MALWARE_SCANNER"] = "disabled"
os.environ["LEGAL_ORGANIZATION_NAME"] = ""
os.environ["LEGAL_ORGANIZATION_UNIT"] = ""
os.environ["LEGAL_ORGANIZATION_DOMAIN"] = ""
os.environ["LEGAL_PUBLIC_SERVICE_BRANCH"] = ""

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def admin(client: TestClient) -> dict[str, object]:
    response = client.post(
        "/api/v1/auth/setup",
        json={
            "username": "admin.local",
            "display_name": "Administrateur local",
            "password": "Correct-Horse-9!Battery",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("legal_csrf") or ""}
