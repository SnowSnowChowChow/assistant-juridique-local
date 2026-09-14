from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.legal_sources.piste import JudilibreConnector, LegifranceConnector, PisteClient
from app.rag.ingestion import LegalIngestor
from app.storage.models import SyncRun, WatchItem, utcnow

INITIAL_CODES = {
    "Code général de la fonction publique",
    "Code pénitentiaire",
    "Code de procédure pénale",
    "Code des relations entre le public et l'administration",
    "Code civil",
}
WATCH_QUERIES = (
    "fonction publique discipline agent",
    "administration pénitentiaire détenu",
    "agent public maladie accident service",
    "fonctionnaire syndicat temps travail rémunération",
)


def normalized(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", value.casefold()).strip()


class LegalSyncService:
    def __init__(self, ingestor: LegalIngestor, client: PisteClient) -> None:
        self.ingestor = ingestor
        self.legifrance = LegifranceConnector(client)
        self.judilibre = JudilibreConnector(client)

    async def run(self, db: AsyncSession, sync_run: SyncRun, sources: list[str]) -> None:
        sync_run.status = "running"
        sync_run.started_at = utcnow()
        await db.commit()
        errors: list[str] = []
        try:
            if "legifrance" in sources:
                await self._sync_codes(db, sync_run, errors)
            if "judilibre" in sources:
                await self._sync_judilibre(db, sync_run, errors)
            if "justice_administrative" in sources:
                errors.append(
                    "Le connecteur open data administratif est préparé pour la phase 2 mais non activé dans cette V1."
                )
            sync_run.status = "partial" if errors else "complete"
        except Exception as exc:
            errors.append(str(exc))
            sync_run.status = "failed"
        sync_run.errors_json = json.dumps(errors, ensure_ascii=False)
        sync_run.completed_at = utcnow()
        await db.commit()

    async def _sync_codes(self, db: AsyncSession, sync_run: SyncRun, errors: list[str]) -> None:
        codes = await self.legifrance.list_codes()
        wanted = {normalized(title): title for title in INITIAL_CODES}
        matched: set[str] = set()
        for code in codes:
            key = normalized(code["title"])
            target = next((name for name in wanted if name == key or name in key), None)
            if not target:
                continue
            matched.add(target)
            try:
                payload = await self.legifrance.get_code(code["id"], date.today())
                content = self.legifrance.flatten_code(payload)
                if not content:
                    raise ValueError("aucun article retourné")
                result = await self.ingestor.ingest(
                    db,
                    title=wanted[target],
                    content=content,
                    category="code",
                    source="legifrance",
                    source_url=f"https://www.legifrance.gouv.fr/codes/id/{code['id']}",
                    external_id=code["id"],
                    version_label=date.today().isoformat(),
                    effective_from=date.today(),
                )
                if result.unchanged:
                    continue
                if result.new_document:
                    sync_run.texts_added += 1
                else:
                    sync_run.texts_modified += 1
                await db.commit()
            except Exception as exc:
                errors.append(f"{wanted[target]} : {exc}")
        for missing in wanted.keys() - matched:
            errors.append(f"Code non trouvé dans la liste Légifrance : {wanted[missing]}")

    async def _sync_judilibre(self, db: AsyncSession, sync_run: SyncRun, errors: list[str]) -> None:
        seen: set[str] = set()
        since = date.today() - timedelta(days=30)
        for query in WATCH_QUERIES:
            try:
                results = await self.judilibre.search(query, page_size=20, date_start=since)
            except Exception as exc:
                errors.append(f"Judilibre ({query}) : {exc}")
                continue
            sync_run.cases_analyzed += len(results)
            for result in results:
                identifier = str(result.get("id") or result.get("number") or "")
                if not identifier or identifier in seen:
                    continue
                seen.add(identifier)
                text_value = str(result.get("text") or result.get("summary") or "").strip()
                if len(text_value) < 100:
                    continue
                score = self._relevance(query, result)
                if score < 0.55:
                    continue
                decision_date = self._parse_date(result.get("decision_date"))
                title = " — ".join(
                    part
                    for part in (
                        str(result.get("jurisdiction") or "Juridiction judiciaire"),
                        str(result.get("number") or identifier),
                    )
                    if part
                )
                ingest = await self.ingestor.ingest(
                    db,
                    title=title,
                    content=text_value,
                    category="jurisprudence",
                    source="judilibre",
                    source_url=f"https://www.courdecassation.fr/decision/{identifier}",
                    external_id=identifier,
                    publication_date=decision_date,
                )
                if ingest.unchanged:
                    continue
                db.add(
                    WatchItem(
                        title=title,
                        summary=str(result.get("summary") or text_value[:600]),
                        theme=query,
                        relevance_score=score,
                        relevance_reason="Correspondance directe avec les thèmes juridiques prioritaires.",
                        jurisdiction=str(result.get("jurisdiction") or "") or None,
                        decision_number=str(result.get("number") or "") or None,
                        decision_date=decision_date,
                        source_url=f"https://www.courdecassation.fr/decision/{identifier}",
                    )
                )
                sync_run.cases_added += 1
                await db.commit()

    def _relevance(self, query: str, result: dict[str, Any]) -> float:
        haystack = " ".join(
            str(result.get(key) or "") for key in ("text", "summary", "themes", "visa")
        ).casefold()
        terms = set(re.findall(r"[\wÀ-ÿ'-]{4,}", query.casefold()))
        overlap = sum(term in haystack for term in terms) / max(1, len(terms))
        publication = str(result.get("publication") or "").casefold()
        authority = 0.15 if publication and publication not in {"", "inédit"} else 0.0
        return min(1.0, 0.35 + 0.5 * overlap + authority)

    def _parse_date(self, value: Any) -> date | None:
        if not value:
            return None
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None
