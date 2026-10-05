# syntax=docker/dockerfile:1
FROM node:22-bookworm-slim AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS backend-core
COPY --from=ghcr.io/astral-sh/uv:0.12.22 /uv /uvx /usr/local/bin/
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra documents --no-install-project
COPY backend/app ./app
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra documents --no-editable \
        --reinstall-package assistant-juridique-local

# Optional semantic search dependencies. Models themselves are never built into the image.
FROM backend-core AS backend-rag
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra documents --extra rag --no-editable

FROM backend-core AS test
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --extra documents --extra dev --no-editable
COPY backend/tests ./tests
ENV PATH="/app/backend/.venv/bin:$PATH" LEGAL_AUTOMATIC_SOURCE_SYNC=false
CMD ["pytest", "-q"]

FROM python:3.12-slim-bookworm AS runtime-core
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates libreoffice-writer libgomp1 \
        fonts-dejavu-core fonts-crosextra-carlito fonts-crosextra-caladea \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 rag \
    && useradd --uid 10001 --gid rag --create-home rag \
    && mkdir -p /app/data /app/cache \
    && chown -R rag:rag /app/data /app/cache
WORKDIR /app/backend
COPY --from=backend-core /app/backend/.venv ./.venv
COPY --from=backend-core /app/backend/app ./app
COPY --from=frontend-build /build/frontend/dist /app/frontend/dist
ENV PATH="/app/backend/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HOME=/home/rag HF_HOME=/app/cache/huggingface \
    TORCH_HOME=/app/cache/torch
USER rag
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=4)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

FROM runtime-core AS runtime-rag
COPY --from=backend-rag /app/backend/.venv /app/backend/.venv
