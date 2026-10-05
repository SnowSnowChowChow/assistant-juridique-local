from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from datetime import date, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.cancellation import await_completion
from app.legal_sources.administrative import JusticeAdministrativeConnector
from app.legal_sources.piste import (
    JudilibreConnector,
    LegifranceConnector,
    PisteClient,
    safe_source_error,
)
from app.rag.ingestion import LegalIngestor
from app.rag.transactions import rollback_corpus_write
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
        self.administrative_connection: dict[str, Any] = {
            "configured": True, "validated": None, "checked_at": None,
            "last_success_at": None, "error": None,
        }
        self._connection_check_lock = asyncio.Lock()

    def connection_status(self, source: str) -> dict[str, Any]:
        if source == "justice_administrative":
            return dict(self.administrative_connection)
        return self.legifrance.client.connection_status(source)

    async def check_connections(self) -> None:
        """Vérifie les accès sans collecter de décisions ni lancer une indexation."""
        async with self._connection_check_lock:
            await self.legifrance.health()
            await self.judilibre.health()
            try:
                await self.justice_administrative.recent_archives()
                self._record_administrative_access()
            except Exception as exc:
                self._record_administrative_access(exc)

    def _record_administrative_access(self, error: Exception | None = None) -> None:
        now = utcnow()
        self.administrative_connection.update(
            validated=error is None, checked_at=now,
            last_success_at=now if error is None else self.administrative_connection["last_success_at"],
            error=safe_source_error(error) if error is not None else None,
        )

    async def run(self, db: AsyncSession, sync_run: SyncRun, sources: list[str]) -> None:
        # The same lock also protects corpus uploads; ingest() never acquires it itself.
        async with self.ingestor.corpus_lock:
            await self._run_locked(db, sync_run, list(dict.fromkeys(sources)))

    async def _run_locked(self, db: AsyncSession, sync_run: SyncRun, sources: list[str]) -> None:
        children: list[SyncRun] = []
        try:
            await self._run_sources_locked(db, sync_run, sources, children)
        except asyncio.CancelledError:
            await await_completion(self._record_interrupted(db, sync_run, children))
            raise

    async def _run_sources_locked(
        self, db: AsyncSession, sync_run: SyncRun, sources: list[str], children: list[SyncRun],
    ) -> None:
        sync_run.status = "running"
        sync_run.started_at = utcnow()
        await await_completion(db.commit())
        errors: list[str] = []
        operations = {
            "legifrance": self._sync_codes,
            "judilibre": self._sync_judilibre,
            "justice_administrative": self._sync_justice_administrative,
            "historical_administrative": self._sync_historical_administrative,
        }
        for source in sources:
            operation = operations.get(source)
            if operation is None:
                errors.append("Source de synchronisation inconnue")
                continue
            child = sync_run
            if len(sources) > 1:
                child = SyncRun(source=source, status="running", started_at=utcnow())
                db.add(child)
                children.append(child)
                await await_completion(db.commit())
            source_errors: list[str] = []
            try:
                await operation(db, child, source_errors)
                child.status = "partial" if source_errors else "complete"
            except Exception as exc:
                await self._rollback_document(db, child)
                source_errors.append(safe_source_error(exc))
                child.status = "failed"
            child.errors_json = json.dumps(source_errors, ensure_ascii=False)
            child.completed_at = utcnow()
            await await_completion(db.commit())
            errors.extend(f"{source} : {error}" for error in source_errors)
            if child is not sync_run:
                await db.refresh(sync_run)
                for counter in ("texts_added", "texts_modified", "cases_analyzed", "cases_added"):
                    setattr(sync_run, counter, getattr(sync_run, counter) + getattr(child, counter))
        if len(sources) > 1:
            sync_run.status = "partial" if errors else "complete"
        elif not sources or sources[0] not in operations:
            sync_run.status = "failed"
        sync_run.errors_json = json.dumps(errors, ensure_ascii=False)
        sync_run.completed_at = utcnow()
        await await_completion(db.commit())

    @staticmethod
    async def _record_interrupted(db: AsyncSession, sync_run: SyncRun, children: list[SyncRun]) -> None:
        await db.rollback()
        await db.refresh(sync_run)
        # Cancellation may arrive just as the final status commit succeeds.
        if sync_run.completed_at is not None and sync_run.status != "running":
            return
        message = "Synchronisation interrompue avant son terme."
        counters = ("texts_added", "texts_modified", "cases_analyzed", "cases_added")
        for child in children:
            await db.refresh(child)
            if child.status == "running":
                child.status = "partial" if any(
                    getattr(child, field) for field in ("texts_added", "texts_modified", "cases_added")
                ) else "failed"
                child.errors_json = json.dumps([message], ensure_ascii=False)
                child.completed_at = utcnow()
        if children:
            for counter in counters:
                setattr(sync_run, counter, sum(getattr(child, counter) for child in children))
        sync_run.status = "partial" if any(
            getattr(sync_run, field) for field in ("texts_added", "texts_modified", "cases_added")
        ) else "failed"
        sync_run.errors_json = json.dumps([message], ensure_ascii=False)
        sync_run.completed_at = utcnow()
        await db.commit()

    @staticmethod
    async def _rollback_document(db: AsyncSession, sync_run: SyncRun) -> None:
        await db.rollback()
        await db.refresh(sync_run)

    async def _ingest_document(
        self, db: AsyncSession, sync_run: SyncRun, *, is_code: bool = False,
        watch_item: WatchItem | None = None, **kwargs: Any,
    ) -> None:
        result = None
        commit_task = None
        try:
            # One complete SQL transaction per document. A first SQLite SAVEPOINT
            # can commit on RELEASE before the outer Session.commit() is called.
            # Les compteurs d'analyse peuvent être dirty avant cette étape.
            # ingest() prépare les vecteurs sans autoflush ; le premier flush
            # n'arrive qu'après le calcul CPU, dans cette transaction unique.
            result = await self.ingestor.ingest(db, **kwargs)
            if not result.unchanged and watch_item is not None:
                db.add(watch_item)
            if not result.unchanged:
                if is_code:
                    if result.new_document:
                        sync_run.texts_added += 1
                    else:
                        sync_run.texts_modified += 1
                elif result.new_document:
                    sync_run.cases_added += 1
            commit_task = asyncio.create_task(db.commit())
            await await_completion(commit_task)
        except BaseException:
            await await_completion(rollback_corpus_write(db, self.ingestor, result, commit_task))
            await await_completion(db.refresh(sync_run))
            raise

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
                await self._ingest_document(
                    db, sync_run, is_code=True,
                    title=wanted[target],
                    content=content,
                    category="code",
                    source="legifrance",
                    source_url=f"https://www.legifrance.gouv.fr/codes/id/{code['id']}",
                    external_id=code["id"],
                    version_label=date.today().isoformat(),
                    # The snapshot date is not the date each article entered into force.
                    effective_from=None,
                )
            except Exception as exc:
                await self._rollback_document(db, sync_run)
                errors.append(f"{wanted[target]} : {safe_source_error(exc)}")
        for missing in wanted.keys() - matched:
            errors.append(f"Code non trouvé dans la liste Légifrance : {wanted[missing]}")

    async def _sync_justice_administrative(
        self, db: AsyncSession, sync_run: SyncRun, errors: list[str]
    ) -> None:
        try:
            archives = await self.justice_administrative.recent_archives()
            self._record_administrative_access()
        except Exception as exc:
            self._record_administrative_access(exc)
            raise
        for archive_url in archives:
            try:
                decisions = await self.justice_administrative.decisions_from_archive(archive_url)
            except Exception as exc:
                errors.append(f"Justice administrative ({archive_url.rsplit('/', 1)[-1]}) : {safe_source_error(exc)}")
                continue
            sync_run.cases_analyzed += len(decisions)
            for decision in decisions:
                try:
                    await self._ingest_document(
                        db, sync_run,
                        title=decision.title,
                        content=decision.content,
                        category="jurisprudence_administrative",
                        source="justice_administrative",
                        source_url=decision.source_url,
                        external_id=decision.external_id,
                        number=decision.number,
                        publication_date=decision.decision_date,
                    )
                except Exception as exc:
                    await self._rollback_document(db, sync_run)
                    errors.append(f"Justice administrative ({decision.title}) : {safe_source_error(exc)}")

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
                errors.append(f"Légifrance CETAT ({query}) : {safe_source_error(exc)}")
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
                    await self._ingest_document(
                        db, sync_run,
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
                    remaining -= 1
                except Exception as exc:
                    await self._rollback_document(db, sync_run)
                    errors.append(f"Légifrance CETAT ({text_id}) : {safe_source_error(exc)}")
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
                errors.append(f"Légifrance JURI historique ({query}) : {safe_source_error(exc)}")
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
                    await self._ingest_document(
                        db, sync_run,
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
                    remaining -= 1
                except Exception as exc:
                    await self._rollback_document(db, sync_run)
                    errors.append(f"Légifrance JURI ({text_id}) : {safe_source_error(exc)}")

    async def _sync_judilibre(self, db: AsyncSession, sync_run: SyncRun, errors: list[str]) -> None:
        seen: set[str] = set()
        since = date.today() - timedelta(days=30)
        successful_searches = 0
        for query in WATCH_QUERIES:
            try:
                results = await self.judilibre.search(query, page_size=20, date_start=since)
                successful_searches += 1
            except Exception as exc:
                errors.append(f"Judilibre ({query}) : {safe_source_error(exc)}")
                continue
            sync_run.cases_analyzed += len(results)
            for result in results:
                identifier = str(result.get("id") or "")
                if not identifier or identifier in seen:
                    continue
                seen.add(identifier)
                try:
                    # Search results are previews: only /decision supplies the full text.
                    decision = {**result, **await self.judilibre.get_decision(identifier)}
                    text_value = str(decision.get("text") or "").strip()
                    if len(text_value) < 100:
                        errors.append(f"Judilibre ({identifier}) : texte intégral non exploitable")
                        continue
                    score = self._relevance(query, decision)
                    if score < 0.55:
                        continue
                    decision_date = self._parse_date(decision.get("decision_date"))
                    title = " — ".join(
                        part for part in (
                            str(decision.get("jurisdiction") or "Juridiction judiciaire"),
                            str(decision.get("number") or identifier),
                        ) if part
                    )
                    await self._ingest_document(
                        db, sync_run,
                        title=title,
                        content=text_value,
                        category="jurisprudence",
                        source="judilibre",
                        source_url=f"https://www.courdecassation.fr/decision/{identifier}",
                        external_id=identifier,
                        number=str(decision.get("number") or "") or None,
                        publication_date=decision_date,
                        watch_item=WatchItem(
                            title=title,
                            summary=str(decision.get("summary") or text_value[:600]),
                            theme=query,
                            relevance_score=score,
                            relevance_reason="Correspondance directe avec les thèmes juridiques prioritaires.",
                            jurisdiction=str(decision.get("jurisdiction") or "") or None,
                            decision_number=str(decision.get("number") or "") or None,
                            decision_date=decision_date,
                            source_url=f"https://www.courdecassation.fr/decision/{identifier}",
                        ),
                    )
                except Exception as exc:
                    await self._rollback_document(db, sync_run)
                    errors.append(f"Judilibre ({identifier}) : {safe_source_error(exc)}")
        if successful_searches == 0:
            raise RuntimeError("Aucune recherche Judilibre n'a abouti")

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
