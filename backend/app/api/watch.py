from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, authenticate
from app.domain.schemas import WatchItemView
from app.storage.database import get_session
from app.storage.models import WatchItem

router = APIRouter(prefix="/watch", tags=["veille juridique"])


@router.get("", response_model=list[WatchItemView])
async def list_watch_items(
    _context: AuthContext = Depends(authenticate),
    db: AsyncSession = Depends(get_session),
) -> list[WatchItemView]:
    rows = (
        await db.scalars(select(WatchItem).order_by(WatchItem.detected_at.desc()).limit(200))
    ).all()
    return [WatchItemView.model_validate(row) for row in rows]
