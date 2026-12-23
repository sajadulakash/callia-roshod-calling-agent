"""Callbacks: work out the time in Bangladesh time, move it into calling hours, say it in Bangla."""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Call, Callback
from ..timeutil import DHAKA, to_dhaka
from . import hours
from .app_settings import AppSettings

_BN = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
_WEEKDAYS_BN = ["সোমবার", "মঙ্গলবার", "বুধবার", "বৃহস্পতিবার", "শুক্রবার", "শনিবার", "রবিবার"]
DAYS = {"today": 0, "tomorrow": 1, "day_after_tomorrow": 2}


class CallbackError(ValueError):
    pass


def bn_digits(value: object) -> str:
    return str(value).translate(_BN)


def _part_of_day(hour: int) -> str:
    if 4 <= hour < 12:
        return "সকাল"
    if 12 <= hour < 15:
        return "দুপুর"
    if 15 <= hour < 18:
        return "বিকাল"
    if 18 <= hour < 20:
        return "সন্ধ্যা"
    return "রাত"


def time_bn(due: datetime, now: datetime) -> str:
    """e.g. 'আজ বিকাল ৫টা ৩০ মিনিটে', 'আগামীকাল সকাল ৯টায়', 'শনিবার সকাল ১০টায়'."""
    local, today = to_dhaka(due), to_dhaka(now).date()
    delta = (local.date() - today).days
    day = {0: "আজ", 1: "আগামীকাল", 2: "পরশু"}.get(delta, _WEEKDAYS_BN[local.weekday()])
    hour12 = local.hour % 12 or 12
    clock = f"{bn_digits(hour12)}টা {bn_digits(local.minute)} মিনিটে" if local.minute else f"{bn_digits(hour12)}টায়"
    return f"{day} {_part_of_day(local.hour)} {clock}"


def compute_due(
    now: datetime,
    s: AppSettings,
    minutes_from_now: int | None = None,
    clock_time: str | None = None,
    day: str | None = None,
) -> tuple[datetime, bool]:
    """Return (due time, moved). `moved` is True when it was moved into calling hours."""
    local_now = to_dhaka(now)
    if minutes_from_now is not None:
        minutes = int(minutes_from_now)
        if not 1 <= minutes <= 60 * 24 * 14:
            raise CallbackError("minutes_from_now must be between 1 and 20160")
        wanted = local_now + timedelta(minutes=minutes)
    elif clock_time:
        try:
            h, m = (int(x) for x in clock_time.strip().split(":"))
            target = time(h, m)
        except (ValueError, TypeError) as exc:
            raise CallbackError("clock_time must be HH:MM in 24-hour time") from exc
        offset = DAYS.get((day or "today").strip(), None)
        if offset is None:
            raise CallbackError("day must be today, tomorrow or day_after_tomorrow")
        wanted = datetime.combine(local_now.date() + timedelta(days=offset), target, DHAKA)
        if wanted <= local_now:
            # "5 o'clock" said at 16:00 most likely means 17:00; otherwise the next day.
            if wanted + timedelta(hours=12) > local_now and h < 12:
                wanted += timedelta(hours=12)
            else:
                wanted += timedelta(days=1)
    else:
        raise CallbackError("Give minutes_from_now, or clock_time and day")

    due = hours.next_opening(wanted, s)
    return due, due != wanted


async def schedule(
    session: AsyncSession,
    call: Call,
    due: datetime,
    requested_text: str | None,
) -> Callback:
    """Replace any earlier scheduled callback for this employee. The caller commits."""
    await session.execute(
        update(Callback)
        .where(Callback.employee_id == call.employee_id, Callback.status == "scheduled")
        .values(status="cancelled")
    )
    await session.flush()
    cb = Callback(
        employee_id=call.employee_id,
        employee_name=call.employee_name,
        branch_id=call.branch_id,
        due_at=due,
        requested_text=(requested_text or "")[:500] or None,
        source_call_id=call.id,
        status="scheduled",
    )
    session.add(cb)
    await session.flush()
    return cb


async def due_callbacks(session: AsyncSession, now: datetime, limit: int = 20) -> list[Callback]:
    rows = await session.scalars(
        select(Callback)
        .where(Callback.status == "scheduled", Callback.due_at <= now)
        .order_by(Callback.due_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(rows)


def new_call_id() -> uuid.UUID:
    return uuid.uuid4()
