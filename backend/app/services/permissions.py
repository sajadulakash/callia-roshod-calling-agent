"""Calling on/off and do-not-call. Setting do-not-call cancels queued calls and callbacks
in the same transaction (handoff section 9).
"""

from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Call, Callback, CallPermission
from . import audit, events


async def _upsert(session: AsyncSession, employee_id: str, actor: str, **values) -> CallPermission | None:
    old = await session.get(CallPermission, employee_id)
    before = (
        {"calling_enabled": old.calling_enabled, "do_not_call": old.do_not_call, "reason": old.reason} if old else None
    )
    stmt = insert(CallPermission).values(employee_id=employee_id, changed_by=actor, **values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[CallPermission.employee_id],
        set_={**values, "changed_by": actor, "changed_at": stmt.excluded.changed_at},
    )
    await session.execute(stmt)
    if old is not None:
        await session.refresh(old)
    return before  # type: ignore[return-value]


async def cancel_pending(session: AsyncSession, employee_id: str, reason: str) -> None:
    await session.execute(
        update(Call)
        .where(Call.employee_id == employee_id, Call.status == "queued")
        .values(status="cancelled", status_reason=reason)
    )
    await session.execute(
        update(Callback)
        .where(Callback.employee_id == employee_id, Callback.status == "scheduled")
        .values(status="cancelled")
    )


async def set_do_not_call(session: AsyncSession, employee_id: str, reason: str, actor: str) -> None:
    before = await _upsert(session, employee_id, actor, do_not_call=True, reason=reason[:500])
    await cancel_pending(session, employee_id, "DO_NOT_CALL")
    await audit.log(session, actor, "permission.dnc_on", employee_id, before, {"do_not_call": True, "reason": reason})
    await events.notify(session, "queue", "employees")


async def remove_do_not_call(session: AsyncSession, employee_id: str, reason: str, actor: str) -> None:
    before = await _upsert(session, employee_id, actor, do_not_call=False, reason=reason[:500])
    await audit.log(session, actor, "permission.dnc_off", employee_id, before, {"do_not_call": False, "reason": reason})
    await events.notify(session, "employees")


async def set_calling(
    session: AsyncSession, employee_ids: list[str], enabled: bool, actor: str, reason: str | None = None
) -> int:
    for employee_id in employee_ids:
        values = {"calling_enabled": enabled}
        if reason is not None:
            values["reason"] = reason[:500]
        before = await _upsert(session, employee_id, actor, **values)
        if not enabled:
            await cancel_pending(session, employee_id, "CALLING_OFF")
        await audit.log(
            session, actor, "permission.calling_on" if enabled else "permission.calling_off", employee_id, before,
            {"calling_enabled": enabled, **({"reason": reason} if reason else {})},
        )
    await events.notify(session, "queue", "employees")
    return len(employee_ids)
