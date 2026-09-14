from __future__ import annotations

import json

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, require_admin, require_admin_csrf
from app.domain.schemas import JobView, SyncRequest
from app.storage.database import get_session
from app.storage.models import AuditEvent, Job, LegalDocument, LegalVersion, SyncRun

router = APIRouter(prefix="/admin", tags=["administration"])


@router.get("/corpus")
async def corpus_stats(
    _context: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    documents = await db.scalar(select(func.count(LegalDocument.id)))
    versions = await db.scalar(select(func.count(LegalVersion.id)))
    return {"documents": documents or 0, "versions": versions or 0}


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
