from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import Settings
from app.legal_sources.piste import (
    JudilibreConnector,
    LegifranceConnector,
    PisteClient,
    retry_after_seconds,
)
from app.legal_sources.sync import INITIAL_CODES, LegalSyncService
from app.rag.ingestion import IngestResult
from app.storage.database import Base, build_engine
from app.storage.models import LegalDocument, SyncRun, WatchItem, utcnow


def source_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None, data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'sources.db').as_posix()}",
        piste_client_id="client-example", piste_client_secret="private-example",
        piste_key_id="", automatic_source_sync=False,
    )


def mock_token() -> None:
    respx.post("https://oauth.piste.gouv.fr/api/oauth/token").mock(
        return_value=httpx.Response(200, json={"access_token": "local-test-token", "expires_in": 3600})
    )


@pytest.mark.asyncio
@respx.mock
async def test_credentials_do_not_claim_authenticated_access(tmp_path: Path) -> None:
    client = PisteClient(source_settings(tmp_path))
    assert client.configured
    assert client.authentication["validated"] is False
    assert client.connection_status("judilibre")["validated"] is None
    mock_token()
    respx.get(f"{client.settings.judilibre_base_url}/search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    assert await JudilibreConnector(client).health()
    assert client.authentication["validated"] is True
    assert client.connection_status("judilibre")["validated"] is True
    assert client.connection_status("legifrance")["validated"] is None
    # OAuth succeeded without imposing an unrelated KeyId requirement.
    assert client.settings.piste_key_id == ""


@pytest.mark.asyncio
@respx.mock
async def test_legifrance_check_uses_one_supported_metadata_record(tmp_path: Path) -> None:
    client = PisteClient(source_settings(tmp_path))
    mock_token()
    route = respx.post(f"{client.settings.legifrance_base_url}/list/code").mock(
        return_value=httpx.Response(200, json={"results": [{"id": "LEGITEXT-example"}]}),
    )
    assert await LegifranceConnector(client).health() is True
    assert route.call_count == 1
    assert json.loads(route.calls[0].request.content) == {"pageNumber": 1, "pageSize": 1}
    assert client.connection_status("legifrance")["validated"] is True


@pytest.mark.asyncio
@respx.mock
async def test_legifrance_check_rejects_an_unusable_response(tmp_path: Path) -> None:
    client = PisteClient(source_settings(tmp_path))
    mock_token()
    respx.post(f"{client.settings.legifrance_base_url}/list/code").mock(
        return_value=httpx.Response(200, json={"unexpected": "not a list response"}),
    )
    assert await LegifranceConnector(client).health() is False
    assert client.connection_status("legifrance")["validated"] is False


@pytest.mark.asyncio
@respx.mock
async def test_rate_limit_attempts_are_bounded_and_errors_hide_http_body(tmp_path: Path) -> None:
    client = PisteClient(source_settings(tmp_path))
    mock_token()
    endpoint = respx.get(f"{client.settings.judilibre_base_url}/search").mock(
        return_value=httpx.Response(429, text="private-example local-test-token", headers={"Retry-After": "0"})
    )
    assert await JudilibreConnector(client).health() is False
    assert endpoint.call_count == 3
    state = client.connection_status("judilibre")
    assert state["validated"] is False
    assert "429" in state["error"]
    assert "private-example" not in str(state)
    assert "local-test-token" not in str(state)
    assert retry_after_seconds("999999") == 15
    assert retry_after_seconds("Wed, 21 Oct 2099 07:28:00 GMT") == 15
    assert retry_after_seconds("invalid") == 1
    assert retry_after_seconds("nan") == 1


@pytest.mark.asyncio
@respx.mock
async def test_judilibre_pagination_stays_bounded_on_official_endpoint(tmp_path: Path) -> None:
    client = PisteClient(source_settings(tmp_path))
    mock_token()
    route = respx.get(f"{client.settings.judilibre_base_url}/search").mock(side_effect=[
        httpx.Response(200, json={
            "results": [{"id": f"first-{index}"} for index in range(10)],
            "next_page": "https://untrusted.invalid/steal-token?page=1",
        }),
        httpx.Response(200, json={
            "results": [{"id": f"second-{index}"} for index in range(10)],
            "next_page": "page=2",
        }),
    ])
    results = await JudilibreConnector(client).search("fonction publique", page_size=20, date_start=date(2026, 9, 1))
    assert len(results) == 20
    assert route.call_count == 2
    assert [call.request.url.params["page"] for call in route.calls] == ["0", "1"]
    assert all(call.request.url.params["page_size"] == "10" for call in route.calls)
    assert all(call.request.url.params["date_end"] == date.today().isoformat() for call in route.calls)


@pytest.mark.asyncio
@respx.mock
async def test_judilibre_fetches_full_decision_and_rejects_summary_only(tmp_path: Path) -> None:
    client = PisteClient(source_settings(tmp_path))
    mock_token()
    route = respx.get(f"{client.settings.judilibre_base_url}/decision").mock(side_effect=[
        httpx.Response(200, json={"id": "decision-one", "text": "Texte intégral officiel"}),
        httpx.Response(200, json={"id": "decision-two", "summary": "Aperçu seulement"}),
    ])
    connector = JudilibreConnector(client)
    assert (await connector.get_decision("decision-one"))["text"] == "Texte intégral officiel"
    assert route.calls[0].request.url.params["id"] == "decision-one"
    with pytest.raises(ValueError, match="Texte intégral"):
        await connector.get_decision("decision-two")


class DocumentRecordingIngestor:
    def __init__(self, fail_id: str = "") -> None:
        self.corpus_lock = asyncio.Lock()
        self.fail_id = fail_id
        self.received: list[dict] = []
        self.discarded: list[IngestResult] = []
        self.vectors = SimpleNamespace(mark_dirty=AsyncMock())

    async def ingest(self, db, **kwargs) -> IngestResult:
        self.received.append(kwargs)
        document = LegalDocument(
            external_id=kwargs["external_id"], title=kwargs["title"],
            category=kwargs["category"], source=kwargs["source"],
        )
        db.add(document)
        await db.flush()
        if kwargs["external_id"] == self.fail_id:
            raise ValueError("private-example must not reach stored errors")
        return IngestResult(document.id, "version", 1, new_document=True, chunk_ids=[document.id])

    async def discard(self, result: IngestResult) -> None:
        self.discarded.append(result)


@pytest.mark.asyncio
async def test_document_rollback_preserves_next_code_and_unknown_effective_date(tmp_path: Path) -> None:
    settings = source_settings(tmp_path)
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    ingestor = DocumentRecordingIngestor(fail_id="LEGITEXT-0")
    service = LegalSyncService(ingestor, PisteClient(settings))
    codes = [{"id": f"LEGITEXT-{index}", "title": name} for index, name in enumerate(sorted(INITIAL_CODES))]
    service.legifrance.list_codes = AsyncMock(return_value=codes)
    service.legifrance.get_code = AsyncMock(return_value={"text": "snapshot"})
    service.legifrance.flatten_code = lambda _: "Article 1\nContenu officiel fictif"
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            run = SyncRun(source="legifrance")
            db.add(run)
            await db.commit()
            await service.run(db, run, ["legifrance"])
            assert run.status == "partial"
            assert run.texts_added == 4
            assert await db.scalar(select(func.count(LegalDocument.id))) == 4
            assert "private-example" not in run.errors_json
            assert all(item["effective_from"] is None for item in ingestor.received)
            assert all(item["version_label"] == date.today().isoformat() for item in ingestor.received)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_failed_sql_commit_marks_index_uncertain_instead_of_deleting_vectors(tmp_path: Path, monkeypatch) -> None:
    settings = source_settings(tmp_path)
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    ingestor = DocumentRecordingIngestor()
    service = LegalSyncService(ingestor, PisteClient(settings))
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            run = SyncRun(source="legifrance")
            db.add(run)
            await db.commit()
            monkeypatch.setattr(db, "commit", AsyncMock(side_effect=RuntimeError("SQL commit refused")))
            async with ingestor.corpus_lock:
                with pytest.raises(RuntimeError, match="SQL commit refused"):
                    await service._ingest_document(
                        db, run, is_code=True, external_id="one-code", title="Code fictif",
                        content="Article fictif", category="code", source="legifrance",
                    )
            assert len(ingestor.discarded) == 0
            ingestor.vectors.mark_dirty.assert_awaited_once()
            assert run.texts_added == 0
            assert await db.scalar(select(func.count(LegalDocument.id))) == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_judilibre_sync_indexes_full_text_once_instead_of_search_preview(tmp_path: Path) -> None:
    settings = source_settings(tmp_path)
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    ingestor = DocumentRecordingIngestor()
    service = LegalSyncService(ingestor, PisteClient(settings))
    full_text = ("Texte intégral officiel : fonction publique discipline agent. " * 8).strip()
    service.judilibre.search = AsyncMock(return_value=[{
        "id": "decision-one", "text": "Aperçu court à ne pas indexer",
    }])
    service.judilibre.get_decision = AsyncMock(return_value={
        "id": "decision-one", "text": full_text, "number": "24-12345",
        "decision_date": "2026-10-01", "jurisdiction": "Cour de cassation",
    })
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            run = SyncRun(source="judilibre")
            db.add(run)
            await db.commit()
            await service.run(db, run, ["judilibre"])
            assert run.status == "complete"
            assert len(ingestor.received) == 1
            assert ingestor.received[0]["content"] == full_text
            assert ingestor.received[0]["publication_date"] == date(2026, 10, 1)
            assert ingestor.received[0]["number"] == "24-12345"
            assert service.judilibre.get_decision.call_count == 1
            assert await db.scalar(select(func.count(WatchItem.id))) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_manual_and_automatic_runs_share_the_same_corpus_lock(tmp_path: Path) -> None:
    settings = source_settings(tmp_path)
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    service = LegalSyncService(DocumentRecordingIngestor(), PisteClient(settings))
    maximum, active = 0, 0

    async def slow_source(db, run, errors) -> None:
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.02)
        active -= 1

    service._sync_codes = slow_source

    async def execute() -> None:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            run = SyncRun(source="legifrance")
            db.add(run)
            await db.commit()
            await service.run(db, run, ["legifrance"])

    try:
        await asyncio.gather(execute(), execute())
        assert maximum == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_scheduler_runs_three_sources_once_and_never_imports_history(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    settings = source_settings(tmp_path)
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    calls: list[list[str]] = []

    async def record_source(db, run, sources) -> None:
        calls.append(sources)
        run.started_at = utcnow()
        run.completed_at = utcnow()
        run.status = "complete"
        await db.commit()

    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "settings", settings)
    monkeypatch.setattr(main, "get_services", lambda: SimpleNamespace(sync=SimpleNamespace(run=record_source)))
    try:
        await main.sync_due_official_sources(asyncio.Event())
        await main.sync_due_official_sources(asyncio.Event())
        assert calls == [["legifrance"], ["judilibre"], ["justice_administrative"]]
        async with factory() as db:
            rows = (await db.scalars(select(SyncRun))).all()
            assert {row.source for row in rows} == {
                "legifrance:auto", "judilibre:auto", "justice_administrative:auto"
            }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_grouped_manual_run_preserves_individual_source_failures(tmp_path: Path) -> None:
    settings = source_settings(tmp_path)
    engine = build_engine(settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    service = LegalSyncService(DocumentRecordingIngestor(), PisteClient(settings))

    async def success(db, run, errors) -> None:
        run.texts_added = 2

    async def failure(db, run, errors) -> None:
        raise RuntimeError("private-example should not be recorded")

    service._sync_codes = success
    service._sync_judilibre = failure
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            parent = SyncRun(source="legifrance,judilibre")
            db.add(parent)
            await db.commit()
            await service.run(db, parent, ["legifrance", "judilibre"])
            rows = (await db.scalars(select(SyncRun))).all()
            states = {row.source: row.status for row in rows}
            assert states == {"legifrance,judilibre": "partial", "legifrance": "complete", "judilibre": "failed"}
            assert parent.texts_added == 2
            assert "private-example" not in parent.errors_json
    finally:
        await engine.dispose()
