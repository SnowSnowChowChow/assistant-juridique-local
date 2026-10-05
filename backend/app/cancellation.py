from __future__ import annotations

import asyncio
from collections.abc import Awaitable


async def await_completion[T](operation: Awaitable[T]) -> T:
    """Finish an operation already started before propagating cancellation.

    Cancelling an await does not stop a worker thread or a database commit.
    The caller keeps its locks until this operation has a definite outcome,
    including when shutdown requests cancellation more than once.
    """
    task = asyncio.ensure_future(operation)
    cancellation: asyncio.CancelledError | None = None
    while True:
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            if task.cancelled():
                raise
            cancellation = exc
        except BaseException as exc:
            if cancellation is not None:
                raise cancellation from exc
            raise
        else:
            if cancellation is not None:
                raise cancellation
            return result
