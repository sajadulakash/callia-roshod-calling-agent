"""Credit spent after calls (handoff section 13).

Spending in the N days after an answered call. Each purchase counts once, for the latest
answered call before it. With a date only, counting starts the day AFTER the call.
Label: "Spending that followed a call. Not proof that the call caused it."
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Call
from ..roshod.base import Purchase, RoshodSource
from ..timeutil import to_dhaka


def attribute(purchases: list[Purchase], answered: list[datetime], days: int) -> list[tuple[Purchase, datetime]]:
    """Pair each purchase with the latest answered call before it, within `days`."""
    calls = sorted(answered)
    pairs = []
    for p in purchases:
        if p.at is not None:
            before = [c for c in calls if c < p.at]
            if before and p.at - before[-1] <= timedelta(days=days):
                pairs.append((p, before[-1]))
        else:
            before = [c for c in calls if to_dhaka(c).date() < p.date]
            if before and (p.date - to_dhaka(before[-1]).date()).days <= days:
                pairs.append((p, before[-1]))
    return pairs


async def credit_spent_after_calls(
    session: AsyncSession, roshod: RoshodSource, start: datetime, end: datetime, branch_id: str | None, days: int
) -> Decimal:
    stmt = select(Call.employee_id).where(
        Call.answered_at.is_not(None), Call.answered_at >= start, Call.answered_at < end
    ).distinct()
    if branch_id:
        stmt = stmt.where(Call.branch_id == branch_id)
    employees = list(await session.scalars(stmt))
    total = Decimal(0)
    for employee_id in employees:
        answered = list(
            await session.scalars(
                select(Call.answered_at).where(Call.employee_id == employee_id, Call.answered_at.is_not(None))
            )
        )
        first = to_dhaka(min(answered)).date()
        last = to_dhaka(max(answered)).date() + timedelta(days=days)
        purchases = await roshod.get_purchases(employee_id, first, last)
        for p, call_at in attribute(purchases, answered, days):
            if start <= call_at < end:
                total += p.amount
    return total
