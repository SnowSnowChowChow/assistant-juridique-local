from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.legal_sources.administrative import JusticeAdministrativeConnector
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
HISTORICAL_ADMINISTRATIVE_QUERIES = (
    "fonction publique notation",
    "fonction publique évaluation professionnelle",
    "fonction publique congé longue maladie",
    "fonction publique congé longue durée",
    "administration pénitentiaire notation",
    "administration pénitentiaire évaluation professionnelle",
    "exécution jugement notation fonctionnaire",
    "fonction publique mutation mobilité affectation",
    "fonction publique disponibilité détachement réintégration",
    "fonction publique temps de travail heures supplémentaires",
    "fonction publique protection fonctionnelle harcèlement",
    "agent public insuffisance professionnelle",
    "agent public révocation procédure disciplinaire",
    "agent public retraite indemnité licenciement",
    "administration pénitentiaire discipline mutation",
)
HISTORICAL_JUDICIAL_QUERIES = (
    "droit du travail licenciement discrimination",
    "droit du travail harcèlement moral",
    "fonction publique agent contractuel contrat travail",
    "fonction publique rémunération congés maladie",
    "fonction publique protection fonctionnelle responsabilité",
    "fonction publique discipline licenciement",
    "droit du travail rupture conventionnelle licenciement",
    "droit du travail congé maladie inaptitude",
    "droit du travail temps de travail rémunération",
    "droit du travail accident travail faute inexcusable",
)


def normalized(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", value.casefold()).strip()


class LegalSyncService:
    def __init__(self, ingestor: LegalIngestor, client: PisteClient) -> None:
        self.ingestor = ingestor
        self.legifrance = LegifranceConnector(client)
        self.judilibre = JudilibreConnector(client)
        self.justice_administrative = JusticeAdministrativeConnector(client.settings)

    async def run(self, db: AsyncSession, sync_run: SyncRun, sources: list[str]) -> None:
        sync_run.status = "running"
        sync_run.started_at = utcnow()
        await db.commit()
        errors: list[str] = []
        try:
            if "legifrance" in sources:
                await self._run_source("Légifrance", self._sync_codes, db, sync_run, errors)
            if "judilibre" in sources:
                await self._run_source("Judilibre", self._sync_judilibre, db, sync_run, errors)
            if "justice_administrative" in sources:
                await self._run_source(
                    "Justice administrative récente",
                    self._sync_justice_administrative,
                    db,
                    sync_run,
                    errors,
                )
            if "historical_administrative" in sources:
                await self._run_source(
                    "Légifrance CETAT historique",
                    self._sync_historical_administrative,
                    db,
                    sync_run,
                    errors,
                )
            sync_run.status = "partial" if errors else "complete"
        except Exception as exc:
            errors.append(str(exc))
            sync_run.status = "failed"
        sync_run.errors_json = json.dumps(errors, ensure_ascii=False)
        sync_run.completed_at = utcnow()
        await db.commit()

    async def _run_source(self, label: str, operation, *args) -> None:  # type: ignore[no-untyped-def]
        try:
            await operation(*args)
        except Exception as exc:
            errors = args[-1]
            errors.append(f"{label} : {exc}")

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

    async def _sync_justice_administrative(
        self, db: AsyncSession, sync_run: SyncRun, errors: list[str]
    ) -> None:
        try:
            archives = await self.justice_administrative.recent_archives()
        except Exception as exc:
            errors.append(f"Justice administrative (index) : {exc}")
            return
        for archive_url in archives:
            try:
                decisions = await self.justice_administrative.decisions_from_archive(archive_url)
            except Exception as exc:
                errors.append(f"Justice administrative ({archive_url.rsplit('/', 1)[-1]}) : {exc}")
                continue
            sync_run.cases_analyzed += len(decisions)
            for decision in decisions:
                try:
                    ingest = await self.ingestor.ingest(
                        db,
                        title=decision.title,
                        content=decision.content,
                        category="jurisprudence_administrative",
                        source="justice_administrative",
                        source_url=decision.source_url,
                        external_id=decision.external_id,
                        number=decision.number,
                        publication_date=decision.decision_date,
                    )
                    if ingest.unchanged:
                        continue
                    if ingest.new_document:
                        sync_run.cases_added += 1
                    await db.commit()
                except Exception as exc:
                    errors.append(f"Justice administrative ({decision.title}) : {exc}")

    async def _sync_historical_administrative(
        self, db: AsyncSession, sync_run: SyncRun, errors: list[str]
    ) -> None:
        """Constitue un socle CETAT historique, sans tenter d'aspirer tout Légifrance."""
        settings = self.legifrance.client.settings
        seen: set[str] = set()
        remaining = max(1, settings.historical_administrative_jurisprudence_max_total)
        for query in HISTORICAL_ADMINISTRATIVE_QUERIES:
            if remaining <= 0:
                break
            try:
                results = await self.legifrance.search_administrative_jurisprudence(
                    query,
                    since=settings.historical_administrative_jurisprudence_since,
                    page_size=min(settings.historical_administrative_jurisprudence_max_per_query, remaining),
                )
            except Exception as exc:
                errors.append(f"Légifrance CETAT ({query}) : {exc}")
                continue
            sync_run.cases_analyzed += len(results)
            for result in results:
                if remaining <= 0:
                    break
                text_id = self.legifrance.administrative_result_id(result)
                if not text_id or text_id in seen:
                    continue
                seen.add(text_id)
                try:
                    payload = await self.legifrance.get_administrative_decision(text_id)
                    content = self.legifrance.extract_administrative_content(payload)
                    if len(content) < 300:
                        errors.append(f"Légifrance CETAT ({text_id}) : texte non exploitable")
                        continue
                    ingest = await self.ingestor.ingest(
                        db,
                        title=self.legifrance.administrative_result_title(result, text_id),
                        content=content,
                        category="jurisprudence_administrative_historique",
                        source="legifrance_cetat",
                        source_url=f"https://www.legifrance.gouv.fr/ceta/id/{text_id}",
                        external_id=text_id,
                        publication_date=self._parse_date(
                            result.get("date") or result.get("decisionDate") or result.get("dateDecision")
                        ),
                    )
                    if ingest.new_document:
                        sync_run.cases_added += 1
                    remaining -= 1
                    await db.commit()
                except Exception as exc:
                    errors.append(f"Légifrance CETAT ({text_id}) : {exc}")
        await self._sync_historical_judicial(db, sync_run, errors)

    async def _sync_historical_judicial(
        self, db: AsyncSession, sync_run: SyncRun, errors: list[str]
    ) -> None:
        settings = self.legifrance.client.settings
        seen: set[str] = set()
        remaining = max(1, settings.historical_administrative_jurisprudence_max_total // 3)
        for query in HISTORICAL_JUDICIAL_QUERIES:
            if remaining <= 0:
                break
            try:
                results = await self.legifrance.search_judicial_jurisprudence(
                    query,
                    since=settings.historical_administrative_jurisprudence_since,
                    page_size=min(settings.historical_administrative_jurisprudence_max_per_query, remaining),
                )
            except Exception as exc:
                errors.append(f"Légifrance JURI historique ({query}) : {exc}")
                continue
            sync_run.cases_analyzed += len(results)
            for result in results:
                if remaining <= 0:
                    break
                text_id = self.legifrance.administrative_result_id(result)
                if not text_id or text_id in seen:
                    continue
                seen.add(text_id)
                try:
                    payload = await self.legifrance.get_administrative_decision(text_id)
                    content = self.legifrance.extract_administrative_content(payload)
                    if len(content) < 300:
                        continue
                    ingest = await self.ingestor.ingest(
                        db,
                        title=self.legifrance.administrative_result_title(result, text_id),
                        content=content,
                        category="jurisprudence_judiciaire_historique",
                        source="legifrance_juri",
                        source_url=f"https://www.legifrance.gouv.fr/juri/id/{text_id}",
                        external_id=text_id,
                        publication_date=self._parse_date(
                            result.get("date") or result.get("decisionDate") or result.get("dateDecision")
                        ),
                    )
                    if ingest.new_document:
                        sync_run.cases_added += 1
                    remaining -= 1
                    await db.commit()
                except Exception as exc:
                    errors.append(f"Légifrance JURI ({text_id}) : {exc}")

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
