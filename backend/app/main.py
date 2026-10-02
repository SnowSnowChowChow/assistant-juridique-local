from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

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


async def automatic_administrative_sync(stop: asyncio.Event) -> None:
    """Exécute la veille administrative au démarrage puis à l'intervalle configuré.

    Une exécution réussie récente est réutilisée, et un échec sera retenté à la
    prochaine vérification. Cette tâche ne passe pas par la file liée à un
    utilisateur : elle est propre au corpus partagé de l'instance.
    """
    if not settings.automatic_source_sync:
        return
    interval_hours = max(1, settings.administrative_jurisprudence_sync_hours)
    while not stop.is_set():
        try:
            async with SessionLocal() as db:
                latest = await db.scalar(
                    select(SyncRun.completed_at)
                    .where(
                        SyncRun.source.contains("justice_administrative"),
                        SyncRun.status.in_(("complete", "partial")),
                    )
                    .order_by(SyncRun.completed_at.desc())
                    .limit(1)
                )
                due = latest is None or latest <= utcnow() - timedelta(hours=interval_hours)
                if due:
                    sync_run = SyncRun(source="justice_administrative:auto")
                    db.add(sync_run)
                    await db.commit()
                    await get_services().sync.run(db, sync_run, ["justice_administrative"])
        except Exception:
            # Les erreurs détaillées sont conservées dans SyncRun quand la tâche a
            # pu être créée. Le serveur reste disponible même si la source externe
            # est momentanément indisponible.
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=3600)
        except TimeoutError:
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI):  # type: ignore[no-untyped-def]
    await initialize_database()
    await provision_default_word_template()
    await get_services().vectors.initialize()
    runner = JobRunner()
    task = asyncio.create_task(runner.run_forever(), name="persistent-job-runner")
    automatic_sync_stop = asyncio.Event()
    automatic_sync_task = asyncio.create_task(
        automatic_administrative_sync(automatic_sync_stop),
        name="administrative-jurisprudence-sync",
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
    return {
        "status": "ok",
        "llm_mode": "mock" if settings.llm_base_url.startswith("mock://") else "local",
        "piste_configured": get_services().piste.configured,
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
