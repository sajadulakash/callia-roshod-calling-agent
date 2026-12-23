"""Live updates via PostgreSQL LISTEN/NOTIFY (no Redis needed at this size).

Worker and API both send on CHANNEL; the API forwards each event to dashboard WebSockets.
WAKE_CHANNEL asks the worker to run its loop now (e.g. right after "Call now").
"""

from __future__ import annotations

import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CHANNEL = "callia_events"
WAKE_CHANNEL = "callia_worker_wake"


async def notify(session: AsyncSession, *types: str) -> None:
    """Delivered when the transaction commits, so listeners never see uncommitted state."""
    for t in types:
        await session.execute(text("SELECT pg_notify(:c, :p)"), {"c": CHANNEL, "p": json.dumps({"type": t})})


async def wake_worker(session: AsyncSession) -> None:
    await session.execute(text("SELECT pg_notify(:c, '')"), {"c": WAKE_CHANNEL})
