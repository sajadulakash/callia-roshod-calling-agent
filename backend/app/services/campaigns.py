"""Campaigns, the gap to a threshold, and choosing the pitch (handoff section 8).

The server does all arithmetic. Callia only reads the results.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Campaign
from ..roshod.base import Purchase
from .money import taka

QUALIFIED, REACHABLE, OUT_OF_REACH = "QUALIFIED", "REACHABLE", "OUT_OF_REACH"
OPEN = "OPEN"  # 'other' campaign with no spend amount: everyone can join, no progress to track
NEVER_SPENT, CAMPAIGN_GAP, CREDIT_REMINDER = "NEVER_SPENT", "CAMPAIGN_GAP", "CREDIT_REMINDER"


@dataclass(frozen=True)
class CampaignResult:
    campaign: Campaign
    result: str
    gap: Decimal
    spent_inside: Decimal


def evaluate(c: Campaign, purchases: list[Purchase], balance: Decimal) -> tuple[str, Decimal]:
    if c.threshold is None:
        return OPEN, Decimal(0)
    inside = [p.amount for p in purchases if c.starts_on <= p.date <= c.ends_on]

    if c.basis == "cumulative":
        gap = max(Decimal(0), Decimal(c.threshold) - sum(inside, Decimal(0)))
    elif c.type == "lottery" and any(p.amount >= c.threshold for p in purchases
                                     if c.starts_on <= p.date <= c.ends_on and not p.total):
        gap = Decimal(0)  # already entered
    else:
        gap = Decimal(c.threshold)

    if gap == 0:
        return QUALIFIED, gap
    if gap > balance:
        return OUT_OF_REACH, gap
    return REACHABLE, gap


def campaign_state(c: Campaign, today: date) -> str:
    if c.stopped_at is not None or c.ends_on < today:
        return "ended"
    if c.starts_on > today:
        return "upcoming"
    return "active"


async def active_campaigns(session: AsyncSession, branch_id: str, today: date) -> list[Campaign]:
    rows = await session.scalars(
        select(Campaign).where(
            Campaign.branch_id == branch_id,
            Campaign.stopped_at.is_(None),
            Campaign.starts_on <= today,
            Campaign.ends_on >= today,
        )
    )
    return list(rows)


def evaluate_all(campaigns: list[Campaign], purchases: list[Purchase], balance: Decimal) -> list[CampaignResult]:
    out = []
    for c in campaigns:
        result, gap = evaluate(c, purchases, balance)
        spent = sum((p.amount for p in purchases if c.starts_on <= p.date <= c.ends_on), Decimal(0))
        out.append(CampaignResult(c, result, gap, spent))
    # Smallest reachable gap first; Callia mentions only the first.
    order = {REACHABLE: 0, OPEN: 1, QUALIFIED: 2, OUT_OF_REACH: 3}
    out.sort(key=lambda r: (order[r.result], r.gap, r.campaign.id or 0))
    return out


def choose_pitch(ever_spent: bool, results: list[CampaignResult]) -> str:
    if not ever_spent:
        return NEVER_SPENT
    if any(r.result == REACHABLE for r in results):
        return CAMPAIGN_GAP
    return CREDIT_REMINDER


def reward_sentence_bn(
    type_: str, basis: str, threshold: Decimal | None, discount_amount: Decimal | None, reward_text_bn: str,
    spent_inside: Decimal | None = None, gap: Decimal | None = None,
) -> str:
    """What Callia says about a campaign: the admin's Bangla text, exactly as written."""
    return reward_text_bn.strip()


def progress_sentence_bn(basis: str, spent_inside: Decimal | None, gap: Decimal | None, qualified: bool = False) -> str | None:
    """The person's own progress, said before the admin's text. None when there is nothing to add.

    A per-purchase campaign never says "spend X more": earlier spending does not count.
    """
    if qualified:
        return "আপনি এর মধ্যেই এই অফারের যোগ্য হয়েছেন।"
    if basis == "cumulative" and spent_inside is not None and gap is not None and spent_inside > 0:
        return f"এই অফারে আপনি এর মধ্যে {taka(spent_inside)} টাকার কেনাকাটা করেছেন, আর {taka(gap)} টাকার করলেই হবে।"
    return None


def preview(c: Campaign) -> str:
    return reward_sentence_bn(c.type, c.basis, c.threshold, c.discount_amount, c.reward_text_bn)
