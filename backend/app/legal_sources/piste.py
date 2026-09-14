from __future__ import annotations

import asyncio
import re
import time
from datetime import date
from typing import Any
from urllib.parse import urlparse

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import Settings, get_settings

OFFICIAL_HOSTS = {
    "api.piste.gouv.fr",
    "oauth.piste.gouv.fr",
    "sandbox-api.piste.gouv.fr",
    "sandbox-oauth.piste.gouv.fr",
}


def sanitize_legal_query(value: str) -> str:
    # Retire adresses électroniques, téléphones, identifiants longs et noms écrits en capitales.
    value = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", " ", value)
    value = re.sub(r"(?<!\d)(?:\+33|0)[1-9](?:[ .-]?\d{2}){4}(?!\d)", " ", value)
    value = re.sub(r"\b\d{8,}\b", " ", value)
    value = re.sub(
        r"\b(?:M(?:me)?\.?\s+)?[A-ZÀ-ÖØ-Ý]{2,}(?:[- ][A-ZÀ-ÖØ-Ý]{2,})+\b", " personne ", value
    )
    return re.sub(r"\s+", " ", value).strip()[:500]


class PisteClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._token: str | None = None
        self._expires_at = 0.0
        self._token_lock = asyncio.Lock()
        for url in (
            self.settings.piste_oauth_url,
            self.settings.legifrance_base_url,
            self.settings.judilibre_base_url,
        ):
            if urlparse(url).hostname not in OFFICIAL_HOSTS:
                raise ValueError(f"Hôte sortant non autorisé : {urlparse(url).hostname}")

    @property
    def configured(self) -> bool:
        return bool(self.settings.piste_client_id and self.settings.piste_client_secret)

    async def token(self) -> str:
        if not self.configured:
            raise RuntimeError("Identifiants PISTE absents")
        async with self._token_lock:
            if self._token and self._expires_at > time.monotonic() + 60:
                return self._token
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    self.settings.piste_oauth_url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self.settings.piste_client_id,
                        "client_secret": self.settings.piste_client_secret,
                        "scope": "openid",
                    },
                    headers={"Accept": "application/json"},
                )
                response.raise_for_status()
                payload = response.json()
            self._token = str(payload["access_token"])
            self._expires_at = time.monotonic() + int(payload.get("expires_in", 3600))
            return self._token

    @retry(
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=8),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    async def request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        if urlparse(url).hostname not in OFFICIAL_HOSTS:
            raise ValueError("Destination réseau non autorisée")
        headers = {"Authorization": f"Bearer {await self.token()}", "Accept": "application/json"}
        if self.settings.piste_key_id:
            headers["KeyId"] = self.settings.piste_key_id
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.request(
                method, url, headers=headers, json=json_body, params=params
            )
            if response.status_code == 401:
                self._token = None
                headers["Authorization"] = f"Bearer {await self.token()}"
                response = await client.request(
                    method, url, headers=headers, json=json_body, params=params
                )
            response.raise_for_status()
            if "application/json" in response.headers.get("content-type", ""):
                return response.json()
            return response.text


class LegifranceConnector:
    def __init__(self, client: PisteClient) -> None:
        self.client = client
        self.base_url = client.settings.legifrance_base_url.rstrip("/")

    async def health(self) -> bool:
        if not self.client.configured:
            return False
        try:
            await self.client.request("GET", f"{self.base_url}/search/ping")
            return True
        except Exception:
            return False

    async def list_codes(self) -> list[dict[str, str]]:
        found: dict[str, dict[str, str]] = {}

        def walk(value: Any) -> None:
            if isinstance(value, dict):
                identifier = next(
                    (
                        item
                        for item in (value.get("id"), value.get("textId"), value.get("cid"))
                        if isinstance(item, str) and item.startswith("LEGITEXT")
                    ),
                    None,
                )
                title = value.get("title") or value.get("titre") or value.get("text")
                if identifier and isinstance(title, str):
                    found[identifier] = {"id": identifier, "title": title}
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        page_number = 1
        page_size = 100  # Limite documentée par l'API Légifrance.
        while True:
            payload = await self.client.request(
                "POST",
                f"{self.base_url}/list/code",
                json_body={"pageNumber": page_number, "pageSize": page_size},
            )
            results = payload.get("results", []) if isinstance(payload, dict) else []
            walk(results)
            total = int(payload.get("totalResultNumber") or 0) if isinstance(payload, dict) else 0
            if not results or len(results) < page_size or (total and page_number * page_size >= total):
                break
            page_number += 1
        return list(found.values())

    async def get_code(self, text_id: str, at_date: date) -> dict[str, Any]:
        return await self.client.request(
            "POST",
            f"{self.base_url}/consult/legiPart",
            json_body={"textId": text_id, "date": at_date.isoformat()},
        )

    def flatten_code(self, payload: dict[str, Any]) -> str:
        articles: list[tuple[str, str]] = []

        def walk(value: Any) -> None:
            if isinstance(value, dict):
                identifier = value.get("id")
                body = value.get("texte") or value.get("text") or value.get("content")
                number = value.get("num") or value.get("number")
                if (
                    isinstance(identifier, str)
                    and identifier.startswith("LEGIARTI")
                    and isinstance(body, str)
                ):
                    heading = f"Article {number}" if number else f"Article {identifier}"
                    articles.append((heading, re.sub(r"<[^>]+>", " ", body).strip()))
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(payload)
        unique: dict[str, str] = {}
        for heading, body in articles:
            unique.setdefault(heading, body)
        return "\n\n".join(f"{heading}\n{body}" for heading, body in unique.items())


class JudilibreConnector:
    def __init__(self, client: PisteClient) -> None:
        self.client = client
        self.base_url = client.settings.judilibre_base_url.rstrip("/")

    async def health(self) -> bool:
        if not self.client.configured:
            return False
        try:
            await self.client.request(
                "GET",
                f"{self.base_url}/search",
                params={"query": "fonction publique", "page_size": 1},
            )
            return True
        except Exception:
            return False

    async def search(
        self, query: str, *, page_size: int = 20, date_start: date | None = None
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "query": sanitize_legal_query(query),
            "page_size": min(page_size, 50),
            "page": 0,
        }
        if date_start:
            params["date_start"] = date_start.isoformat()
        payload = await self.client.request("GET", f"{self.base_url}/search", params=params)
        return list(payload.get("results", []))
