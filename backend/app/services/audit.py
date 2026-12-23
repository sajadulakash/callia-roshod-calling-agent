"""Activity log: every settings change, hang up, permission change, campaign change and call now."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ActivityLog


def _plain(value: Any) -> Any:
    """Make a value JSON-safe."""
    return json.loads(json.dumps(value, default=_default)) if value is not None else None


def _default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(type(value))


async def log(
    session: AsyncSession,
    actor: str,
    action: str,
    target: str | None = None,
    old_value: Any = None,
    new_value: Any = None,
) -> None:
    """Add a row. The caller commits, so the log entry and the change succeed or fail together."""
    session.add(
        ActivityLog(
            actor=actor,
            action=action,
            target=target,
            old_value=_plain(old_value),
            new_value=_plain(new_value),
        )
    )


def staff_actor(user) -> str:
    return f"staff:{user.id}"
