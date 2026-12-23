"""Who may be called (handoff section 7). One function, used everywhere, run twice:
when a call is queued and again just before dialling.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ACTIVE_STATUSES, Call, Callback, CallPermission
from ..roshod.base import Credit, Employee, RoshodSource, RoshodUnavailable
from ..timeutil import month_start, to_dhaka, today_dhaka
from . import hours
from .app_settings import AppSettings

MESSAGES = {
    "NO_CREDIT": "This employee has no Roshod credit left.",
    "DO_NOT_CALL": "This employee asked not to be called.",
    "CALLING_OFF": "Calling is switched off for this employee.",
    "BAD_NUMBER": "The phone number is not a valid Bangladeshi mobile number.",
    "OUTSIDE_HOURS": "Outside calling hours.",
    "MASTER_OFF": "Calling is paused. Turn the master switch on first.",
    "ALREADY_ACTIVE": "This employee already has a call queued or in progress.",
    "CREDIT_RULE": "This employee is outside the credit rules (too little credit left or most of it already spent).",
    "CALLED_RECENTLY": "This employee was called recently.",
    "RETRY_LIMIT": "No answer too many times. Auto calling has stopped for this employee.",
    "DATA_UNAVAILABLE": "Roshod data could not be loaded. Try again shortly.",
    "NOT_ALLOWED_NUMBER": "Test mode: this number is not on the test list, so it cannot be dialled.",
    "NOT_ACTIVE": "This person is no longer an active employee.",
}

# Reasons that stop "Call now" are errors; these are only shown as warnings for it.
CALL_NOW_WARNINGS = {"CREDIT_RULE", "CALLED_RECENTLY"}


@dataclass
class Facts:
    employee: Employee | None
    credit: Credit | None
    added_month: Decimal = Decimal(0)
    spent_month: Decimal = Decimal(0)
    calling_enabled: bool = True
    do_not_call: bool = False
    dnc_reason: str | None = None
    has_active_call: bool = False
    has_scheduled_callback: bool = False
    last_answered_at: datetime | None = None
    last_unanswered_at: datetime | None = None
    last_dialled_at: datetime | None = None
    unanswered_since_answer: int = 0
    data_unavailable: bool = False

    @property
    def percent_spent(self) -> float | None:
        if self.added_month <= 0:
            return None
        return float(round(self.spent_month * 100 / self.added_month, 1))


@dataclass
class Eligibility:
    ok: bool
    reason: str | None = None
    message: str | None = None
    warnings: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "reason": self.reason, "message": self.message, "warnings": self.warnings}


def _fail(code: str, extra: str = "") -> Eligibility:
    return Eligibility(False, code, (MESSAGES[code] + (" " + extra if extra else "")).strip())


def check_eligibility(
    facts: Facts, source: str, now: datetime, s: AppSettings, ignore_global: bool = False
) -> Eligibility:
    """Return ok, or the first reason the call may not happen.

    source: "auto", "callback" or "call_now". Rules per source follow the table in section 7.
    The free-slot rule is the dispatcher's job: a call waits in the queue for a slot.
    ignore_global=True skips calling hours and the master switch (for showing each
    employee's own reason on the dashboard; the top bar shows the global state).
    """
    if facts.data_unavailable or facts.employee is None or facts.credit is None:
        return _fail("DATA_UNAVAILABLE")
    if facts.do_not_call:
        return _fail("DO_NOT_CALL")
    if not facts.calling_enabled:
        return _fail("CALLING_OFF")
    if not facts.employee.active:
        return _fail("NOT_ACTIVE")
    if facts.credit.balance <= 0:
        return _fail("NO_CREDIT")
    if not facts.employee.phone:
        return _fail("BAD_NUMBER")

    if source in ("auto", "call_now") and not ignore_global:
        # Calling hours and breaks are for automatic calling only: Call now rings at once.
        if source == "auto" and not hours.is_open(now, s):
            return _fail("OUTSIDE_HOURS", f"Opens {hours.opening_text(hours.next_opening(now, s))}.")
        if not s.master_switch:
            return _fail("MASTER_OFF")
    # Callbacks outside hours or while paused simply wait; the dispatcher never dials then.

    if facts.has_active_call:
        return _fail("ALREADY_ACTIVE")
    if source == "auto" and facts.has_scheduled_callback:
        return _fail("ALREADY_ACTIVE", "A callback is already scheduled.")

    warnings: list[dict] = []

    def rule(code: str, extra: str = "") -> Eligibility | None:
        if source == "auto":
            return _fail(code, extra)
        if source == "call_now":
            warnings.append({"code": code, "message": (MESSAGES[code] + " " + extra).strip()})
        return None  # callbacks skip these rules

    # Staff credit rules
    credit_problem = ""
    if facts.credit.balance <= Decimal(str(s.min_credit_left)):
        credit_problem = f"Credit left is ৳{facts.credit.balance:,.0f}."
    elif facts.percent_spent is not None and facts.percent_spent >= s.skip_if_spent_percent:
        credit_problem = f"Already spent {facts.percent_spent:.0f}% this month."
    if credit_problem and (r := rule("CREDIT_RULE", credit_problem)):
        return r

    # Gap between answered calls; also never two auto attempts on the same day.
    if facts.last_answered_at and s.min_days_between_calls > 0:
        next_allowed = facts.last_answered_at + timedelta(days=s.min_days_between_calls)
        if now < next_allowed and (
            r := rule("CALLED_RECENTLY", f"Last answered call: {to_dhaka(facts.last_answered_at):%d %b}.")
        ):
            return r
    # Auto never dials anyone twice on the same day: retries are on different days, and a
    # call whose start was uncertain (START_UNKNOWN) may already have rung.
    if source == "auto" and facts.last_dialled_at and today_dhaka(facts.last_dialled_at) == today_dhaka(now):
        return _fail("CALLED_RECENTLY", "Already dialled today; retries are on different days.")

    if source == "auto" and facts.unanswered_since_answer > s.no_answer_retries:
        return _fail("RETRY_LIMIT")

    return Eligibility(True, warnings=warnings)


UNANSWERED = ("no_answer", "declined")


async def gather_facts(
    session: AsyncSession,
    roshod: RoshodSource,
    employee_id: str,
    now: datetime,
    exclude_call_id: uuid.UUID | None = None,
    employee: Employee | None = None,
) -> Facts:
    """Load everything check_eligibility needs: fresh Roshod data plus Callia's own records."""
    try:
        employee = employee or await roshod.get_employee(employee_id)
        credit = await roshod.get_credit(employee_id) if employee else None
        first = month_start(today_dhaka(now))
        purchases = await roshod.get_purchases(employee_id, first, None) if employee else []
    except RoshodUnavailable:
        return Facts(None, None, data_unavailable=True)

    facts = Facts(employee, credit)
    if credit:
        facts.added_month = sum((a.amount for a in credit.additions if a.date >= first), Decimal(0))
    facts.spent_month = sum((p.amount for p in purchases), Decimal(0))

    perm = await session.get(CallPermission, employee_id)
    if perm:
        facts.calling_enabled = perm.calling_enabled
        facts.do_not_call = perm.do_not_call
        facts.dnc_reason = perm.reason

    active = select(func.count()).select_from(Call).where(
        Call.employee_id == employee_id, Call.status.in_(ACTIVE_STATUSES)
    )
    if exclude_call_id is not None:
        active = active.where(Call.id != exclude_call_id)
    facts.has_active_call = (await session.scalar(active) or 0) > 0

    facts.has_scheduled_callback = (
        await session.scalar(
            select(func.count())
            .select_from(Callback)
            .where(Callback.employee_id == employee_id, Callback.status == "scheduled")
        )
        or 0
    ) > 0

    facts.last_answered_at = await session.scalar(
        select(func.max(Call.answered_at)).where(Call.employee_id == employee_id)
    )
    unanswered = select(func.count(), func.max(Call.queued_at)).where(
        Call.employee_id == employee_id, Call.status.in_(UNANSWERED)
    )
    if facts.last_answered_at:
        unanswered = unanswered.where(Call.queued_at > facts.last_answered_at)
    count, last = (await session.execute(unanswered)).one()
    facts.unanswered_since_answer = int(count or 0)
    facts.last_unanswered_at = last
    facts.last_dialled_at = await session.scalar(
        select(func.max(Call.dialled_at)).where(Call.employee_id == employee_id)
    )
    return facts
