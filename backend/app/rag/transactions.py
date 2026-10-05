from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from app.rag.ingestion import IngestResult, LegalIngestor


def commit_succeeded(task: asyncio.Task[None] | None) -> bool:
    return bool(task is not None and task.done() and not task.cancelled() and task.exception() is None)


async def rollback_corpus_write(
    db: AsyncSession,
    ingestor: LegalIngestor,
    result: IngestResult | None,
    commit_task: asyncio.Task[None] | None,
) -> None:
    """Compensate only writes that are certainly not committed.

    A commit task that succeeded must keep its SQL rows and vectors. If a
    commit was attempted but failed, its persistence is not assumed: retain
    the vectors and require offline reconciliation. Before commit, rollback
    can safely be followed by removal of the prepared vector IDs.
    """
    if commit_succeeded(commit_task):
        return
    try:
        await db.rollback()
    except BaseException:
        if result is not None and result.chunk_ids:
            await ingestor.vectors.mark_dirty()
        raise
    if result is not None and result.chunk_ids:
        if commit_task is None:
            await ingestor.discard(result)
        else:
            await ingestor.vectors.mark_dirty()
