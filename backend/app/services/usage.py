"""ElevenLabs credit use this month, and cost estimates for the Call settings page."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Call
from ..timeutil import DHAKA, month_start, today_dhaka
from .app_settings import AppSettings

# Measured on the old Callia: one 264-second call used 2,599 credits.
DEFAULT_CREDITS_PER_MINUTE = 590


def _month_start() -> datetime:
    return datetime.combine(month_start(today_dhaka()), datetime.min.time(), DHAKA)


async def month_credits(session: AsyncSession) -> int:
    total = await session.scalar(
        select(func.coalesce(func.sum(Call.credits_used), 0)).where(Call.queued_at >= _month_start())
    )
    return int(total or 0)


async def over_budget(session: AsyncSession, s: AppSettings) -> bool:
    return bool(s.stop_at_budget and s.monthly_credit_budget and await month_credits(session) >= s.monthly_credit_budget)


async def summary(session: AsyncSession, s: AppSettings) -> dict:
    used = await month_credits(session)
    month = _month_start()
    talk_secs, measured_credits, minutes_month = (
        await session.execute(
            select(
                func.coalesce(func.sum(Call.duration_secs), 0),
                func.coalesce(func.sum(Call.credits_used), 0),
                func.coalesce(func.sum(Call.duration_secs).filter(Call.queued_at >= month), 0),
            ).where(Call.credits_used.is_not(None), Call.credits_used > 0, Call.duration_secs > 0)
        )
    ).one()
    measured = round(measured_credits / (talk_secs / 60)) if talk_secs else None
    per_minute = measured or DEFAULT_CREDITS_PER_MINUTE
    usd_per_credit = (s.plan_price_usd / s.monthly_credit_budget) if s.monthly_credit_budget else 0
    minute_usd = per_minute * usd_per_credit + s.twilio_usd_per_minute
    two_min_usd = 2 * minute_usd
    cost_known = bool(s.twilio_usd_per_minute and s.usd_to_bdt and s.plan_price_usd)
    budget = s.monthly_credit_budget or 0
    left = max(0, budget - used)
    return {
        "credits_month_used": used,
        "credits_month_budget": budget,
        "credits_warning": bool(budget and used >= 0.8 * budget),
        "over_budget": bool(s.stop_at_budget and budget and used >= budget),
        "talk_minutes_month": round(minutes_month / 60, 1),
        "credits_per_minute": per_minute,
        "credits_per_minute_measured": measured is not None,
        # Not shown until the Twilio rate and the exchange rate are both set (0 = not set).
        "cost_per_minute_usd": round(minute_usd, 4) if cost_known else None,
        "cost_per_minute_bdt": round(minute_usd * s.usd_to_bdt, 2) if cost_known else None,
        "cost_two_minute_call_bdt": round(two_min_usd * s.usd_to_bdt, 2) if cost_known else None,
        "calls_left_this_month": int(left / (2 * per_minute)) if per_minute else None,
    }
