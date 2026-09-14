from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import admin, auth, conversations, documents, legal, templates, watch
from app.config import get_settings
from app.jobs import JobRunner
from app.services import get_services
from app.storage import close_database, initialize_database

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):  # type: ignore[no-untyped-def]
    await initialize_database()
    await get_services().vectors.initialize()
    runner = JobRunner()
    task = asyncio.create_task(runner.run_forever(), name="persistent-job-runner")
    try:
        yield
    finally:
        runner.stop()
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5)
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
