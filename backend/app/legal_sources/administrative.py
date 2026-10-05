"""Flux officiel d'open data de la justice administrative.

Le portail du Conseil d'État publie les décisions des TA, CAA et du Conseil
d'État dans des archives XML mensuelles. Ce connecteur ne dépend pas de PISTE :
il télécharge uniquement les archives officielles récentes et retient les
décisions correspondant aux thèmes RH suivis par cette instance.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from urllib.parse import urljoin, urlparse

import httpx
from lxml import etree

from app.config import Settings, get_settings

OFFICIAL_ADMINISTRATIVE_HOST = "opendata.justice-administrative.fr"
ARCHIVE_RE = re.compile(r'href=["\']([^"\']*/?(?:TA|CAA|CE)_\d{6}\.zip)["\']', re.I)
ARCHIVE_PERIOD_RE = re.compile(r"/(?:TA|CAA|CE)_(\d{6})\.zip$", re.I)
WHITESPACE_RE = re.compile(r"\s+")
RELEVANCE_TERMS = (
    "fonction publique",
    "fonctionnaire",
    "agent public",
    "agent pénitentiaire",
    "administration pénitentiaire",
    "notation",
    "évaluation professionnelle",
    "congé de longue maladie",
    "congé maladie",
    "citis",
    "imputabilité au service",
    "accident de service",
    "discipline",
    "rémunération",
)


@dataclass(frozen=True, slots=True)
class AdministrativeDecision:
    external_id: str
    title: str
    content: str
    source_url: str
    number: str | None
    jurisdiction: str | None
    decision_date: date | None


class JusticeAdministrativeConnector:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.base_url = self.settings.administrative_jurisprudence_base_url.rstrip("/")
        if urlparse(self.base_url).hostname != OFFICIAL_ADMINISTRATIVE_HOST:
            raise ValueError("Hôte de justice administrative non autorisé")

    async def recent_archives(self) -> list[str]:
        index_url = f"{self.base_url}/DTA/"
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
            response = await client.get(index_url, headers={"Accept": "text/html"})
            response.raise_for_status()
        found = {urljoin(index_url, match.group(1)) for match in ARCHIVE_RE.finditer(response.text)}
        periods = sorted(
            {
                match.group(1)
                for archive_url in found
                if (match := ARCHIVE_PERIOD_RE.search(archive_url)) is not None
            },
            reverse=True,
        )[: max(1, self.settings.administrative_jurisprudence_months)]
        # On conserve TA, CAA et CE pour chaque mois retenu, pas seulement les
        # deux premières archives de la liste alphabétique.
        return sorted(
            archive_url
            for archive_url in found
            if (match := ARCHIVE_PERIOD_RE.search(archive_url)) is not None
            and match.group(1) in periods
        )

    async def decisions_from_archive(self, archive_url: str) -> list[AdministrativeDecision]:
        if urlparse(archive_url).hostname != OFFICIAL_ADMINISTRATIVE_HOST:
            raise ValueError("Archive de justice administrative non autorisée")
        async with httpx.AsyncClient(timeout=180, follow_redirects=False) as client:
            response = await client.get(archive_url)
            response.raise_for_status()
        try:
            archive = zipfile.ZipFile(BytesIO(response.content))
        except zipfile.BadZipFile as exc:
            raise ValueError("Archive de justice administrative invalide") from exc

        decisions: list[AdministrativeDecision] = []
        limit = max(1, self.settings.administrative_jurisprudence_max_per_archive)
        for member in archive.infolist():
            if len(decisions) >= limit:
                break
            if member.is_dir() or not member.filename.casefold().endswith(".xml"):
                continue
            # Évite les archives ou documents XML anormalement volumineux.
            if member.file_size > 8_000_000:
                continue
            try:
                root = etree.fromstring(
                    archive.read(member),
                    parser=etree.XMLParser(resolve_entities=False, no_network=True, recover=True),
                )
            except etree.XMLSyntaxError:
                continue
            content = WHITESPACE_RE.sub(" ", " ".join(root.itertext())).strip()
            if len(content) < 500 or not self._is_relevant(content):
                continue
            decisions.append(self._decision(root, member.filename, content, archive_url))
        return decisions

    def _decision(
        self, root: etree._Element, filename: str, content: str, archive_url: str
    ) -> AdministrativeDecision:
        number = self._field(root, "numero", "num", "number", "id")
        jurisdiction = self._field(root, "juridiction", "jurisdiction", "formation")
        date_value = self._parse_date(self._field(root, "date", "datelecture", "decisiondate"))
        title_parts = [part for part in (jurisdiction, number) if part]
        title = " — ".join(title_parts) or f"Justice administrative — {filename}"
        external_id = f"{archive_url.rsplit('/', 1)[-1]}:{filename}"
        return AdministrativeDecision(
            external_id=external_id,
            title=title[:500],
            content=content,
            source_url=archive_url,
            number=number[:160] if number else None,
            jurisdiction=jurisdiction,
            decision_date=date_value,
        )

    def _field(self, root: etree._Element, *names: str) -> str | None:
        wanted = {name.casefold() for name in names}
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            local_name = etree.QName(element.tag).localname.casefold()
            if local_name in wanted and element.text:
                value = WHITESPACE_RE.sub(" ", element.text).strip()
                if value:
                    return value
        return None

    def _parse_date(self, value: str | None) -> date | None:
        if not value:
            return None
        match = re.search(r"(\d{4})[-/](\d{2})[-/](\d{2})", value)
        if not match:
            return None
        try:
            return date.fromisoformat("-".join(match.groups()))
        except ValueError:
            return None

    def _is_relevant(self, content: str) -> bool:
        normalized = content.casefold()
        return any(term in normalized for term in RELEVANCE_TERMS)
