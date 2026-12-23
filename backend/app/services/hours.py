"""Calling hours in Bangladesh time, with blocked periods (Friday prayer by default)."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from ..timeutil import DHAKA, to_dhaka
from .app_settings import AppSettings


def _t(text: str) -> time:
    h, m = text.split(":")
    return time(int(h), int(m))


def _blocks_for(day_local: datetime, s: AppSettings) -> list[tuple[datetime, datetime]]:
    out = []
    for p in s.blocked_periods:
        if int(p["weekday"]) == day_local.weekday():
            start = datetime.combine(day_local.date(), _t(p["start"]), DHAKA)
            end = datetime.combine(day_local.date(), _t(p["end"]), DHAKA)
            out.append((start, end))
    return out


def is_open(now: datetime, s: AppSettings) -> bool:
    """True if a call may start at this moment."""
    local = to_dhaka(now)
    if local.weekday() not in (s.calling_days or range(7)):
        return False
    start = datetime.combine(local.date(), _t(s.calling_hours["start"]), DHAKA)
    end = datetime.combine(local.date(), _t(s.calling_hours["end"]), DHAKA)
    if not (start <= local < end):
        return False
    return not any(b_start <= local < b_end for b_start, b_end in _blocks_for(local, s))


def next_opening(after: datetime, s: AppSettings) -> datetime:
    """The first moment at or after `after` when calls are allowed (returned in Dhaka time)."""
    local = to_dhaka(after)
    for _ in range(14 * 4):  # at most two weeks of searching
        if is_open(local, s):
            return local
        if local.weekday() not in (s.calling_days or range(7)):
            local = datetime.combine(local.date() + timedelta(days=1), _t(s.calling_hours["start"]), DHAKA)
            continue
        day_start = datetime.combine(local.date(), _t(s.calling_hours["start"]), DHAKA)
        day_end = datetime.combine(local.date(), _t(s.calling_hours["end"]), DHAKA)
        if local < day_start:
            local = day_start
            continue
        if local >= day_end:
            local = datetime.combine(local.date() + timedelta(days=1), _t(s.calling_hours["start"]), DHAKA)
            continue
        # Inside the day but in a blocked period: jump to its end.
        for b_start, b_end in _blocks_for(local, s):
            if b_start <= local < b_end:
                local = b_end
                break
    raise ValueError("No calling hours found in the next two weeks. Check the settings.")


def opening_text(dt: datetime) -> str:
    """'Opens at 9:00' or 'Opens on Saturday at 9:00', in Bangladesh time, for messages."""
    local = to_dhaka(dt)
    return f"{local.strftime('%A')} at {local.strftime('%H:%M')}"
