from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from datetime import timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.api import admin, auth, conversations, documents, legal, templates, watch
from app.config import get_settings
from app.jobs import JobRunner
from app.services import get_services
from app.storage import SessionLocal, close_database, initialize_database
from app.storage.models import DocumentTemplate, SyncRun, utcnow

settings = get_settings()


async def provision_default_word_template() -> None:
    """Enregistre une fois le canevas livré avec l'application.

    Ainsi, une demande explicite de Word depuis le chat peut produire un DOCX
    sans demander à l'administrateur de réimporter le fichier à chaque instance.
    """
    source = Path(__file__).resolve().parents[2] / "courrier-avocat-canevas.docx"
    if not source.is_file():
        return
    name = "Courrier avocat - canevas"
    async with SessionLocal() as db:
        existing = await db.scalar(
            select(DocumentTemplate).where(
                DocumentTemplate.name == name, DocumentTemplate.active.is_(True)
            )
        )
        if existing:
            return
        data = source.read_bytes()
        mapping = {
            "objet": "{{objet}}",
            "corps": "{{corps}}",
            "formule_politesse": "{{formule_politesse}}",
            "signataire": "{{signataire}}",
        }
        # Vérifie que le canevas livré contient bien toutes ses zones avant stockage.
        get_services().templates.render(data, {value: key for key, value in mapping.items()})
        db.add(
            DocumentTemplate(
                name=name,
                version="1",
                sha256=hashlib.sha256(data).hexdigest(),
                encrypted_path=get_services().files.put("templates", data),
                field_mapping_json=json.dumps(mapping, ensure_ascii=False),
            )
        )
        await db.commit()


OFFICIAL_SOURCES = ("legifrance", "judilibre", "justice_administrative")


async def sync_due_official_sources(stop: asyncio.Event) -> None:
    """Un passage séquentiel ; l'historique depuis 2007 reste toujours manuel."""
    for source in OFFICIAL_SOURCES:
        if stop.is_set():
            return
        try:
            async with SessionLocal() as db:
                latest = await db.scalar(
                    select(SyncRun)
                    .where(
                        SyncRun.source.in_((source, f"{source}:auto")),
                        SyncRun.completed_at.is_not(None),
                    )
                    .order_by(SyncRun.completed_at.desc())
                    .limit(1)
                )
                delay = 1 if latest and latest.status == "failed" else max(1, settings.source_sync_hours)
                previous = latest.completed_at if latest else None
                if previous is not None and previous.tzinfo is None:
                    previous = previous.replace(tzinfo=timezone.utc)
                due = previous is None or previous <= utcnow() - timedelta(hours=delay)
                if due:
                    sync_run = SyncRun(source=f"{source}:auto")
                    db.add(sync_run)
                    await db.commit()
                    await get_services().sync.run(db, sync_run, [source])
        except Exception:
            # run() stores sanitized per-source errors; the next source still runs.
            continue


async def automatic_official_sync(stop: asyncio.Event) -> None:
    """Planifie les trois sources du corpus partagé sans utilisateur propriétaire."""
    if not settings.automatic_source_sync:
        return
    while not stop.is_set():
        await sync_due_official_sources(stop)
        try:
            await asyncio.wait_for(stop.wait(), timeout=3600)
        except TimeoutError:
            continue


automatic_administrative_sync = automatic_official_sync


@asynccontextmanager
async def lifespan(_app: FastAPI):  # type: ignore[no-untyped-def]
    await initialize_database()
    await provision_default_word_template()
    await get_services().vectors.initialize()
    runner = JobRunner()
    task = asyncio.create_task(runner.run_forever(), name="persistent-job-runner")
    automatic_sync_stop = asyncio.Event()
    automatic_sync_task = asyncio.create_task(
        automatic_official_sync(automatic_sync_stop),
        name="official-source-sync",
    )
    try:
        yield
    finally:
        runner.stop()
        task.cancel()
        automatic_sync_stop.set()
        automatic_sync_task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.CancelledError, TimeoutError):
            pass
        try:
            await asyncio.wait_for(automatic_sync_task, timeout=5)
        except (asyncio.CancelledError, TimeoutError):
            pass
        await close_database()


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    docs_url="/api/docs" if settings.env == "development" else None,
    redoc_url=None,
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if settings.cookie_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/api/v1/health/live", tags=["santé"])
async def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/health/ready", tags=["santé"])
async def ready() -> dict[str, object]:
    services = get_services()
    index = await services.vectors.status()
    semantic_ready = bool(index["ready"] and index["profile"]["provider"] == "bge-m3")
    return {
        "status": "ready" if semantic_ready and not settings.llm_base_url.startswith("mock://") else "not_ready",
        "llm_mode": "mock" if settings.llm_base_url.startswith("mock://") else "local",
        "answer_mode": settings.answer_mode,
        "llm_model": settings.llm_model,
        "llm_flash_model": settings.llm_flash_model,
        "piste_configured": services.piste.configured,
        "piste_authentication_validated": services.piste.authentication["validated"],
        "source_access_validated": {
            source: services.sync.connection_status(source)["validated"] for source in OFFICIAL_SOURCES
        },
        "semantic_ready": semantic_ready,
        "index": index,
    }


for api_router in (
    auth.router,
    auth.users_router,
    conversations.router,
    conversations.jobs_router,
    documents.router,
    templates.router,
    templates.generated_router,
    legal.router,
    admin.router,
    watch.router,
):
    app.include_router(api_router, prefix=settings.api_prefix)


if settings.frontend_dist.exists():
    assets = settings.frontend_dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):  # type: ignore[no-untyped-def]
        candidate = (settings.frontend_dist / path).resolve()
        if settings.frontend_dist in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(settings.frontend_dist / "index.html")
else:

    @app.get("/", include_in_schema=False)
    async def no_frontend() -> JSONResponse:
        return JSONResponse(
            {"message": "Backend prêt. Construisez le frontend avec npm run build."}
        )
