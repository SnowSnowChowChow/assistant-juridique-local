from __future__ import annotations

import json

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, require_admin, require_admin_csrf
from app.domain.schemas import JobView, SyncRequest
from app.services import ServiceContainer, get_services
from app.storage.database import get_session
from app.storage.models import AuditEvent, Job, LegalChunk, LegalDocument, LegalVersion, SyncRun

router = APIRouter(prefix="/admin", tags=["administration"])


@router.get("/corpus")
async def corpus_stats(
    _context: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> dict[str, object]:
    documents = await db.scalar(select(func.count(LegalDocument.id)))
    versions = await db.scalar(select(func.count(LegalVersion.id)))
    chunks = await db.scalar(select(func.count(LegalChunk.id)))
    index = await services.vectors.status()
    return {
        "documents": documents or 0, "versions": versions or 0, "chunks": chunks or 0,
        "indexed_chunks": index["indexed_chunks"], "profile_id": index["profile_id"],
        "index": index,
        "answer_mode": services.settings.answer_mode,
        "semantic_ready": bool(index["ready"] and index["profile"]["provider"] == "bge-m3"),
    }


SOURCE_LABELS = {
    "legifrance": "Légifrance — codes prioritaires",
    "judilibre": "Judilibre — jurisprudence judiciaire récente",
    "justice_administrative": "Justice administrative — décisions récentes",
    "historical_administrative": "Légifrance — historique RH depuis 2007",
}


@router.get("/sources")
async def source_statuses(
    _context: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> dict[str, object]:
    sources: list[dict[str, object]] = []
    for key, label in SOURCE_LABELS.items():
        # Aggregate/manual rows have individual children and are deliberately excluded.
        clause = SyncRun.source.in_((key, f"{key}:auto"))
        latest = await db.scalar(
            select(SyncRun).where(clause).order_by(SyncRun.started_at.desc()).limit(1)
        )
        last_complete = await db.scalar(
            select(SyncRun.completed_at).where(clause, SyncRun.status == "complete")
            .order_by(SyncRun.completed_at.desc()).limit(1)
        )
        connection_key = "legifrance" if key == "historical_administrative" else key
        errors = json.loads(latest.errors_json) if latest is not None else []
        sources.append({
            "id": key, "label": label,
            "automatic": key != "historical_administrative" and services.settings.automatic_source_sync,
            "connection": services.sync.connection_status(connection_key),
            "last_complete_at": last_complete,
            "last_run": None if latest is None else {
                "status": latest.status, "started_at": latest.started_at,
                "completed_at": latest.completed_at, "errors": errors,
                "texts_added": latest.texts_added, "texts_modified": latest.texts_modified,
                "cases_added": latest.cases_added, "cases_analyzed": latest.cases_analyzed,
            },
        })
    return {
        "automatic_enabled": services.settings.automatic_source_sync,
        "interval_hours": services.settings.source_sync_hours,
        "authentication": {"configured": services.piste.configured, **services.piste.authentication},
        "sources": sources,
    }


@router.post("/sources/check")
async def check_source_access(
    context: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_session),
    services: ServiceContainer = Depends(get_services),
) -> dict[str, object]:
    await services.sync.check_connections()
    db.add(AuditEvent(actor_id=context.user.id, action="sources.access.check", target_type="sources"))
    await db.commit()
    return await source_statuses(context, db, services)


@router.post("/sync", response_model=JobView, status_code=status.HTTP_202_ACCEPTED)
async def start_sync(
    payload: SyncRequest,
    context: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_session),
) -> JobView:
    sync_run = SyncRun(source=",".join(payload.sources))
    db.add(sync_run)
    await db.flush()
    job = Job(
        owner_id=context.user.id,
        kind="sync",
        payload_json=json.dumps(
            {"sync_run_id": sync_run.id, "sources": payload.sources}, ensure_ascii=False
        ),
    )
    db.add(job)
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="corpus.sync.start",
            target_type="sync_run",
            target_id=sync_run.id,
            metadata_json=json.dumps({"sources": payload.sources}, ensure_ascii=False),
        )
    )
    await db.commit()
    await db.refresh(job)
    return JobView.model_validate(job)


@router.get("/sync")
async def list_sync_runs(
    _context: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, object]]:
    rows = (await db.scalars(select(SyncRun).order_by(SyncRun.started_at.desc()).limit(50))).all()
    return [
        {
            "id": row.id,
            "status": row.status,
            "source": row.source,
            "texts_added": row.texts_added,
            "texts_modified": row.texts_modified,
            "cases_analyzed": row.cases_analyzed,
            "cases_added": row.cases_added,
            "errors": json.loads(row.errors_json),
            "started_at": row.started_at,
            "completed_at": row.completed_at,
        }
        for row in rows
    ]


@router.get("/audit")
async def audit_events(
    _context: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, object]]:
    rows = (
        await db.scalars(select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(200))
    ).all()
    return [
        {
            "id": row.id,
            "actor_id": row.actor_id,
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "created_at": row.created_at,
        }
        for row in rows
    ]
