from __future__ import annotations

import asyncio
import html
import math
import re
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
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


def safe_source_error(exc: Exception) -> str:
    """Messages enregistrables sans corps HTTP, requête ni identifiants."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return {
            401: "authentification refusée (HTTP 401)",
            403: "droits API insuffisants (HTTP 403)",
            404: "ressource officielle introuvable (HTTP 404)",
            429: "quota API atteint après les tentatives limitées (HTTP 429)",
        }.get(code, f"service officiel en erreur (HTTP {code})")
    if isinstance(exc, httpx.TimeoutException):
        return "délai de réponse du service officiel dépassé"
    if isinstance(exc, httpx.NetworkError):
        return "service officiel injoignable"
    return "échec de traitement ; vérifier la configuration et la source"


def retry_after_seconds(value: str | None) -> float:
    """Respecte Retry-After avec au plus 15 secondes par attente et 3 essais."""
    try:
        delay = float(value or "1")
    except ValueError:
        try:
            target = parsedate_to_datetime(value or "")
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            delay = (target - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            delay = 1.0
    return max(0.0, min(delay, 15.0)) if math.isfinite(delay) else 1.0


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
        self.authentication: dict[str, Any] = {
            "validated": False, "checked_at": None, "last_success_at": None, "error": None
        }
        self._source_checks: dict[str, dict[str, Any]] = {}
        for url in (
            self.settings.piste_oauth_url,
            self.settings.legifrance_base_url,
            self.settings.judilibre_base_url,
        ):
            if not self._allowed_url(url):
                raise ValueError(f"Hôte sortant non autorisé : {urlparse(url).hostname}")

    @staticmethod
    def _allowed_url(url: str) -> bool:
        parsed = urlparse(url)
        return (
            parsed.scheme == "https" and parsed.hostname in OFFICIAL_HOSTS
            and parsed.port in (None, 443) and parsed.username is None
        )

    def connection_status(self, source: str) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "validated": None,
            "checked_at": None,
            "last_success_at": None,
            "error": None,
            **self._source_checks.get(source, {}),
        }

    def _record_access(self, source: str | None, error: Exception | None = None) -> None:
        if source is None:
            return
        previous = self._source_checks.get(source, {})
        now = datetime.now(timezone.utc)
        self._source_checks[source] = {
            "validated": error is None,
            "checked_at": now,
            "last_success_at": now if error is None else previous.get("last_success_at"),
            "error": safe_source_error(error) if error is not None else None,
        }

    async def _send(self, client: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(3):
            response = await client.request(method, url, **kwargs)
            if response.status_code != 429 or attempt == 2:
                return response
            await asyncio.sleep(retry_after_seconds(response.headers.get("Retry-After")))
        raise RuntimeError("Nombre de tentatives dépassé")

    @property
    def configured(self) -> bool:
        return bool(self.settings.piste_client_id and self.settings.piste_client_secret)

    async def token(self) -> str:
        if not self.configured:
            raise RuntimeError("Identifiants PISTE absents")
        async with self._token_lock:
            if self._token and self._expires_at > time.monotonic() + 60:
                return self._token
            self.authentication["checked_at"] = datetime.now(timezone.utc)
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await self._send(
                        client, "POST", self.settings.piste_oauth_url,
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
                token = payload.get("access_token") if isinstance(payload, dict) else None
                if not isinstance(token, str) or not token:
                    raise ValueError("Jeton absent")
                self._token = token
                self._expires_at = time.monotonic() + int(payload.get("expires_in", 3600))
                self.authentication.update(
                    validated=True, last_success_at=datetime.now(timezone.utc), error=None
                )
            except Exception as exc:
                self.authentication.update(validated=False, error=safe_source_error(exc))
                raise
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
        if not self._allowed_url(url):
            raise ValueError("Destination réseau non autorisée")
        source = next((key for key, base in (
            ("legifrance", self.settings.legifrance_base_url),
            ("judilibre", self.settings.judilibre_base_url),
        ) if url.startswith(base.rstrip("/") + "/")), None)
        try:
            headers = {"Authorization": f"Bearer {await self.token()}", "Accept": "application/json"}
            if self.settings.piste_key_id:
                headers["KeyId"] = self.settings.piste_key_id
            async with httpx.AsyncClient(timeout=60) as client:
                response = await self._send(
                    client, method, url, headers=headers, json=json_body, params=params
                )
                if response.status_code == 401:
                    self._token = None
                    headers["Authorization"] = f"Bearer {await self.token()}"
                    response = await self._send(
                        client, method, url, headers=headers, json=json_body, params=params
                    )
                response.raise_for_status()
                self._record_access(source)
                if "application/json" in response.headers.get("content-type", ""):
                    return response.json()
                return response.text
        except Exception as exc:
            self._record_access(source, exc)
            raise


class LegifranceConnector:
    def __init__(self, client: PisteClient) -> None:
        self.client = client
        self.base_url = client.settings.legifrance_base_url.rstrip("/")

    async def health(self) -> bool:
        if not self.client.configured:
            return False
        try:
            # Production ping endpoints can return HTTP 500 while the API works.
            # This supported, bounded request verifies access without collecting texts.
            payload = await self.client.request(
                "POST", f"{self.base_url}/list/code",
                json_body={"pageNumber": 1, "pageSize": 1},
            )
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                self.client._record_access("legifrance", ValueError("Réponse de liste inexploitable"))
                return False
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

    async def search_administrative_jurisprudence(
        self, query: str, *, since: date, page_size: int, page_number: int = 1
    ) -> list[dict[str, Any]]:
        """Recherche historique dans le fonds CETAT officiel de Légifrance."""
        found: dict[str, dict[str, Any]] = {}
        remaining, page = max(1, page_size), max(1, page_number)
        while remaining:
            current_size = min(remaining, 100)
            payload = await self.client.request(
                "POST",
                f"{self.base_url}/search",
                json_body={
                    "fond": "CETAT",
                    "recherche": {
                        "champs": [{"typeChamp": "ALL", "operateur": "ET", "criteres": [{"valeur": sanitize_legal_query(query), "proximite": 2, "operateur": "ET", "typeRecherche": "UN_DES_MOTS"}]}],
                        "filtres": [{"facette": "DATE_DECISION", "dates": {"start": since.isoformat(), "end": date.today().isoformat()}}],
                        "fromAdvancedRecherche": False, "pageSize": current_size, "pageNumber": page,
                        "operateur": "ET", "typePagination": "DEFAUT", "sort": "PERTINENCE", "secondSort": "DATE_DESC",
                    },
                },
            )
            raw_results = payload.get("results", []) if isinstance(payload, dict) else []
            for result in raw_results:
                for text_id in self._extract_text_ids(result, "CETATEXT"):
                    # Conserver le titre et les métadonnées renvoyés par la source.
                    record = dict(result) if isinstance(result, dict) else {}
                    record["id"] = text_id
                    found.setdefault(text_id, record)
            if len(raw_results) < current_size:
                break
            remaining -= current_size
            page += 1
        return list(found.values())

    async def search_judicial_jurisprudence(
        self, query: str, *, since: date, page_size: int, page_number: int = 1
    ) -> list[dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        remaining, page = max(1, page_size), max(1, page_number)
        while remaining:
            current_size = min(remaining, 100)
            payload = await self._search_jurisprudence(
                fond="JURI", query=query, since=since, page_size=current_size, page_number=page
            )
            raw_results = payload.get("results", []) if isinstance(payload, dict) else []
            for result in raw_results:
                for text_id in self._extract_text_ids(result, "JURITEXT"):
                    record = dict(result) if isinstance(result, dict) else {}
                    record["id"] = text_id
                    found.setdefault(text_id, record)
            if len(raw_results) < current_size:
                break
            remaining -= current_size
            page += 1
        return list(found.values())

    async def _search_jurisprudence(
        self, *, fond: str, query: str, since: date, page_size: int, page_number: int = 1
    ) -> Any:
        return await self.client.request(
            "POST",
            f"{self.base_url}/search",
            json_body={
                "fond": fond,
                "recherche": {
                    "champs": [{
                        "typeChamp": "ALL",
                        "operateur": "ET",
                        "criteres": [{
                            "valeur": sanitize_legal_query(query),
                            "proximite": 2,
                            "operateur": "ET",
                            "typeRecherche": "UN_DES_MOTS",
                        }],
                    }],
                    "filtres": [{
                        "facette": "DATE_DECISION",
                        "dates": {"start": since.isoformat(), "end": date.today().isoformat()},
                    }],
                    "fromAdvancedRecherche": False,
                    "pageSize": min(max(1, page_size), 100),
                    "pageNumber": max(1, page_number),
                    "operateur": "ET",
                    "typePagination": "DEFAUT",
                    "sort": "PERTINENCE",
                    "secondSort": "DATE_DESC",
                },
            },
        )

    @staticmethod
    def _extract_text_ids(value: Any, prefix: str) -> list[str]:
        ids: list[str] = []

        def collect(item: Any) -> None:
            if isinstance(item, dict):
                for child in item.values():
                    collect(child)
            elif isinstance(item, list):
                for child in item:
                    collect(child)
            elif isinstance(item, str):
                ids.extend(re.findall(rf"{prefix}\d+", item))

        collect(value)
        return list(dict.fromkeys(ids))

    async def get_administrative_decision(self, text_id: str) -> dict[str, Any]:
        payload = await self.client.request(
            "POST", f"{self.base_url}/consult/juri", json_body={"textId": text_id}
        )
        return payload if isinstance(payload, dict) else {"content": str(payload)}

    def extract_administrative_content(self, payload: dict[str, Any]) -> str:
        """Extrait le texte juridique d'une réponse /consult/juri, malgré ses variantes."""
        candidates: list[str] = []
        useful_keys = {"texte", "text", "content", "body", "contenu", "decision", "texteintegral"}

        def walk(value: Any, key: str = "") -> None:
            if isinstance(value, dict):
                for child_key, child in value.items():
                    walk(child, str(child_key).casefold())
            elif isinstance(value, list):
                for child in value:
                    walk(child, key)
            elif isinstance(value, str) and key in useful_keys:
                plain = re.sub(r"<[^>]+>", " ", html.unescape(value))
                plain = re.sub(r"\s+", " ", plain).strip()
                if len(plain) >= 300:
                    candidates.append(plain)

        walk(payload)
        return max(candidates, key=len, default="")

    @staticmethod
    def administrative_result_id(result: dict[str, Any]) -> str | None:
        def find(value: Any) -> str | None:
            if isinstance(value, dict):
                for child in value.values():
                    found = find(child)
                    if found:
                        return found
            elif isinstance(value, list):
                for child in value:
                    found = find(child)
                    if found:
                        return found
            elif isinstance(value, str):
                match = re.search(r"(?:CETATEXT|JURITEXT)\d+", value)
                if match:
                    return match.group(0)
            return None

        found = find(result)
        if found:
            return found
        return None

    @staticmethod
    def administrative_result_title(result: dict[str, Any], text_id: str) -> str:
        candidates: list[str] = []

        def walk(value: Any, key: str = "") -> None:
            if isinstance(value, dict):
                for child_key, child in value.items():
                    walk(child, str(child_key).casefold())
            elif isinstance(value, str) and key in {"title", "titre", "label"} and value.strip():
                candidates.append(value)

        walk(result)
        if candidates:
            return re.sub(r"\s+", " ", candidates[0]).strip()[:500]
        return f"Jurisprudence administrative — {text_id}"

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
        remaining = min(max(1, page_size), 50)
        params: dict[str, Any] = {
            "query": sanitize_legal_query(query),
            "page_size": min(remaining, 10),
            "page": 0,
            "resolve_references": "true",
        }
        if date_start:
            params["date_start"] = date_start.isoformat()
            params["date_end"] = date.today().isoformat()
        found: dict[str, dict[str, Any]] = {}
        # Never follow a URL supplied by the API: page numbers stay on the allowed endpoint.
        while remaining > 0:
            params["page_size"] = min(remaining, 10)
            payload = await self.client.request("GET", f"{self.base_url}/search", params=params)
            if not isinstance(payload, dict):
                raise ValueError("Réponse Judilibre invalide")
            raw_results = payload.get("results", [])
            if not isinstance(raw_results, list):
                raise ValueError("Résultats Judilibre invalides")
            for result in raw_results[:remaining]:
                if isinstance(result, dict) and result.get("id"):
                    found.setdefault(str(result["id"]), result)
            remaining -= len(raw_results)
            if not raw_results or not payload.get("next_page"):
                break
            params["page"] += 1
        return list(found.values())

    async def get_decision(self, identifier: str) -> dict[str, Any]:
        if not identifier or len(identifier) > 160:
            raise ValueError("Identifiant de décision invalide")
        payload = await self.client.request(
            "GET", f"{self.base_url}/decision", params={"id": identifier, "resolve_references": "true"}
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
            raise ValueError("Texte intégral Judilibre absent")
        return payload
