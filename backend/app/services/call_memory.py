"""What Callia remembers from earlier calls to the same employee.

Given to the agent after identity is confirmed, so it can refer back naturally:
"last time the call dropped", "you asked me to call you now", "I told you about Roshod last
time; was there a problem?". It also decides whether Roshod still needs introducing: Callia
explains what Roshod is on the first real conversation only, and later only when asked.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import FINAL_STATUSES, Call, Callback
from ..timeutil import to_dhaka

MAX_CALLS = 3


def _talked(c: Call) -> bool:
    """A real conversation with the right person happened on this call."""
    return bool(c.identity_ok) and c.status == "completed" and c.outcome != "wrong_person"


def _what_happened(c: Call) -> str:
    if c.status == "no_answer":
        return "no_answer"
    if c.status == "declined":
        return "declined"
    if c.status in ("failed", "cancelled", "ended_by_staff"):
        return "not_connected"
    if c.outcome:
        return c.outcome  # interested, not_interested, callback_requested, do_not_call, wrong_person, dropped
    return "dropped" if c.identity_ok else "answered_briefly"


def _when(at: datetime | None, now: datetime) -> str:
    if not at:
        return "earlier"
    days = (to_dhaka(now).date() - to_dhaka(at).date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago"


async def memory(session: AsyncSession, employee_id: str, current_call_id: uuid.UUID | None,
                 now: datetime, this_call_source: str | None = None,
                 this_callback_id: int | None = None) -> dict:
    rows = (await session.execute(
        select(Call)
        .where(Call.employee_id == employee_id, Call.status.in_(FINAL_STATUSES),
               Call.id != current_call_id if current_call_id else True)
        .order_by(Call.queued_at.desc())
        .limit(20)
    )).scalars().all()
    rows = [c for c in rows if c.status != "cancelled"]
    talked = [c for c in rows if _talked(c)]

    callback_texts: dict = {}
    ids = [c.id for c in rows[:MAX_CALLS]]
    if ids:
        for cb in (await session.execute(select(Callback).where(Callback.source_call_id.in_(ids)))).scalars():
            callback_texts[cb.source_call_id] = cb.requested_text

    earlier = []
    for c in rows[:MAX_CALLS]:
        item = {"when": _when(c.dialled_at or c.queued_at, now), "what_happened": _what_happened(c)}
        if c.summary_bn and _talked(c):
            item["summary_bn"] = c.summary_bn
        if callback_texts.get(c.id):
            item["they_asked_to_call_back"] = callback_texts[c.id]
        earlier.append(item)

    out = {
        "roshod_explained_before": bool(talked),
        "earlier_calls": earlier,
    }
    if this_call_source == "callback":
        requested = None
        if this_callback_id:
            cb = await session.get(Callback, this_callback_id)
            requested = cb.requested_text if cb else None
        out["this_is_a_callback"] = {"they_asked": requested or True}
    return out
