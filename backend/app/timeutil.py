"""Times: stored in UTC, shown and reasoned about in Bangladesh time."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

DHAKA = ZoneInfo("Asia/Dhaka")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_dhaka(dt: datetime) -> datetime:
    return dt.astimezone(DHAKA)


def today_dhaka(now: datetime | None = None) -> date:
    return to_dhaka(now or now_utc()).date()


def month_start(day: date) -> date:
    return day.replace(day=1)
