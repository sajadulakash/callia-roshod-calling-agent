"""Staff-editable settings (stored in the settings table), with safe defaults."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Setting
from . import audit

DEFAULTS: dict[str, Any] = {
    "master_switch": False,
    # Automatic calling (the engine picks employees itself). Off: only Call now and callbacks.
    "auto_calling": False,
    "max_simultaneous_calls": 3,
    "calling_hours": {"start": "09:00", "end": "21:00"},
    # Weekdays calls may happen on: 0 = Monday ... 6 = Sunday.
    "calling_days": [0, 1, 2, 3, 4, 5, 6],
    # weekday: 0 = Monday ... 4 = Friday ... 6 = Sunday
    "blocked_periods": [{"weekday": 4, "start": "12:30", "end": "14:30"}],
    "min_credit_left": 0,
    "skip_if_spent_percent": 80,
    "min_days_between_calls": 7,
    "no_answer_retries": 2,
    "attribution_days": 7,
    "max_call_seconds": 300,
    "monthly_minutes_alert": None,
    "monthly_credit_budget": 131000,
    # Stop starting new calls once this month's credits reach the budget.
    "stop_at_budget": True,
    # For cost estimates on the Call settings page.
    "plan_price_usd": 22,  # ElevenLabs plan per month (gives monthly_credit_budget credits)
    "twilio_usd_per_minute": 0,  # 0 = not set yet: cost per minute is not shown
    "usd_to_bdt": 0,  # 0 = not set yet
    # Per-branch changes, e.g. {"HAMIM": {"calling_hours": {...}, "calling_paused": true}}.
    # Anything not set for a branch uses the default above.
    "branch_overrides": {},
}

# Settings a branch can change for itself.
BRANCH_KEYS = (
    "calling_paused",
    "calling_hours",
    "calling_days",
    "blocked_periods",
    "min_days_between_calls",
    "no_answer_retries",
    "skip_if_spent_percent",
    "min_credit_left",
)

# Highest the call limit can be set from the dashboard (raise only after checking the account limit).
MAX_CALL_LIMIT = 15


@dataclass
class AppSettings:
    master_switch: bool = False
    auto_calling: bool = False
    max_simultaneous_calls: int = 3
    calling_hours: dict = field(default_factory=lambda: dict(DEFAULTS["calling_hours"]))
    blocked_periods: list = field(default_factory=lambda: list(DEFAULTS["blocked_periods"]))
    calling_days: list = field(default_factory=lambda: list(DEFAULTS["calling_days"]))
    min_credit_left: float = 0
    skip_if_spent_percent: float = 80
    min_days_between_calls: int = 7
    no_answer_retries: int = 2
    attribution_days: int = 7
    max_call_seconds: int = 300
    monthly_minutes_alert: int | None = None
    monthly_credit_budget: int = 131000
    stop_at_budget: bool = True
    plan_price_usd: float = 22
    twilio_usd_per_minute: float = 0
    usd_to_bdt: float = 0
    branch_overrides: dict = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def for_branch(self, branch_id: str | None) -> "AppSettings":
        """These settings with one branch's own changes applied.

        A paused branch behaves as if the master switch were off, for that branch only.
        """
        own = dict(self.branch_overrides.get(branch_id or "", {}) or {})
        paused = bool(own.pop("calling_paused", False))
        own = {k: v for k, v in own.items() if k in BRANCH_KEYS}
        merged = replace(self, **own)
        if paused:
            merged = replace(merged, master_switch=False)
        return merged

    def branch_paused(self, branch_id: str | None) -> bool:
        return bool((self.branch_overrides.get(branch_id or "", {}) or {}).get("calling_paused", False))


async def load(session: AsyncSession) -> AppSettings:
    values = dict(DEFAULTS)
    for row in (await session.execute(select(Setting))).scalars():
        if row.key in values:
            values[row.key] = row.value
    return AppSettings(**values)


def _hhmm(value: Any) -> str:
    text = str(value)
    hours, minutes = text.split(":")
    h, m = int(hours), int(minutes)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"Not a time: {value}")
    return f"{h:02d}:{m:02d}"


def validate(key: str, value: Any) -> Any:
    """Return the cleaned value or raise ValueError with a plain message."""
    if key not in DEFAULTS and key != "calling_paused":
        raise ValueError(f"Unknown setting: {key}")
    if key == "max_simultaneous_calls":
        n = int(value)
        if not 1 <= n <= MAX_CALL_LIMIT:
            raise ValueError(f"The call limit must be between 1 and {MAX_CALL_LIMIT}.")
        return n
    if key == "calling_hours":
        start, end = _hhmm(value["start"]), _hhmm(value["end"])
        if start >= end:
            raise ValueError("Calling hours must start before they end.")
        return {"start": start, "end": end}
    if key == "calling_days":
        days = sorted({int(d) for d in (value or [])})
        if not days or any(not 0 <= d <= 6 for d in days):
            raise ValueError("Choose at least one calling day.")
        return days
    if key == "blocked_periods":
        out = []
        for p in value or []:
            weekday = int(p["weekday"])
            if not 0 <= weekday <= 6:
                raise ValueError("Weekday must be 0 (Monday) to 6 (Sunday).")
            start, end = _hhmm(p["start"]), _hhmm(p["end"])
            if start >= end:
                raise ValueError("A blocked period must start before it ends.")
            out.append({"weekday": weekday, "start": start, "end": end})
        return out
    if key in ("min_credit_left",):
        n = float(value)
        if n < 0:
            raise ValueError("Minimum credit cannot be negative.")
        return n
    if key == "skip_if_spent_percent":
        n = float(value)
        if not 0 < n <= 100:
            raise ValueError("The percent must be between 1 and 100.")
        return n
    if key in ("min_days_between_calls", "no_answer_retries", "attribution_days"):
        n = int(value)
        if n < 0 or n > 365:
            raise ValueError("Enter a number between 0 and 365.")
        return n
    if key == "max_call_seconds":
        n = int(value)
        if not 60 <= n <= 900:
            raise ValueError("Call length must be between 60 and 900 seconds.")
        return n
    if key in ("master_switch", "auto_calling", "stop_at_budget", "calling_paused"):
        return bool(value)
    if key in ("plan_price_usd", "twilio_usd_per_minute", "usd_to_bdt"):
        n = float(value)
        if n < 0 or n > 100000:
            raise ValueError("Enter a number of 0 or more.")
        return n
    if key == "branch_overrides":
        if not isinstance(value, dict):
            raise ValueError("Branch settings must be a list per branch.")
        out = {}
        for branch_id, changes in value.items():
            if not changes:
                continue
            if not isinstance(changes, dict):
                raise ValueError(f"Settings for branch {branch_id} are not valid.")
            clean = {}
            for k, v in changes.items():
                if k not in BRANCH_KEYS:
                    raise ValueError(f"A branch cannot change {k}.")
                if v is None:
                    continue  # back to the default
                clean[k] = validate(k, v)
            if clean:
                out[str(branch_id)] = clean
        return out
    if key in ("monthly_minutes_alert", "monthly_credit_budget"):
        if value in (None, ""):
            return None if key == "monthly_minutes_alert" else DEFAULTS[key]
        n = int(value)
        if n <= 0:
            raise ValueError("Enter a number above 0.")
        return n
    return value


async def update(session: AsyncSession, changes: dict[str, Any], actor: str) -> AppSettings:
    """Validate, save and log each change. The caller commits."""
    current = (await load(session)).as_dict()
    for key, raw in changes.items():
        value = validate(key, raw)
        if current.get(key) == value:
            continue
        stmt = insert(Setting).values(key=key, value=value, changed_by=actor)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Setting.key],
            set_={"value": stmt.excluded.value, "changed_by": actor, "changed_at": stmt.excluded.changed_at},
        )
        await session.execute(stmt)
        await audit.log(session, actor, f"settings.{key}", key, current.get(key), value)
    return await load(session)


async def ensure_defaults(session: AsyncSession) -> None:
    """Write any missing default (used by the seed script)."""
    existing = set((await session.execute(select(Setting.key))).scalars())
    for key, value in DEFAULTS.items():
        if key not in existing:
            session.add(Setting(key=key, value=value, changed_by="system"))
