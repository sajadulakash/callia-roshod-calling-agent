"""What Callia learns after identity is confirmed: pitch, credit, spending and campaigns."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from ..roshod.base import RoshodSource
from ..timeutil import month_start, today_dhaka
from . import campaigns as camp
from .money import num, taka

GUIDE = {
    camp.NEVER_SPENT: "They have never shopped at Roshod. Follow ROSHOD INTRO first (ask once if they know Roshod), "
                     "then kindly ask why they have not come, listen, and answer with one or two WHY COME points.",
    camp.CAMPAIGN_GAP: "Say campaign.progress_bn (if given), then campaign.sentence_bn exactly as written.",
    camp.CREDIT_REMINDER: "Mention the credit left and the savings on everyday items.",
}
NO_SPENDING_GUIDE = (
    "Mention this month's credit (credit_this_month) and the savings on everyday items. How much they "
    "have already spent is not known: never say how much is left or how much they spent."
)

EVER = date(2000, 1, 1)

# Employee type set by the admin (credit lists): which script to use.
BUYER_NOTES = {
    "regular": "A regular Roshod customer: thank them warmly for shopping at Roshod first.",
    "infrequent": "Shops at Roshod only now and then: encourage shopping there regularly; stress everyday savings.",
    "never": "Has never shopped at Roshod.",
}


async def spending_known(roshod: RoshodSource, employee_id: str) -> bool:
    fn = getattr(roshod, "spending_known", None)
    return await fn(employee_id) if fn else getattr(roshod, "knows_purchases", True)


async def buyer_type(roshod: RoshodSource, employee_id: str) -> str | None:
    fn = getattr(roshod, "buyer_type", None)
    return await fn(employee_id) if fn else None


async def campaign_results(session: AsyncSession, roshod: RoshodSource, employee_id: str, branch_id: str,
                           balance: Decimal, today: date) -> tuple[list[camp.CampaignResult], list]:
    active = await camp.active_campaigns(session, branch_id, today)
    earliest = min((c.starts_on for c in active), default=today)
    purchases = await roshod.get_purchases(employee_id, earliest, today) if active else []
    return camp.evaluate_all(active, purchases, balance), purchases


# Campaigns running at the branch, mentioned on every confirmed call (prompt CAMPAIGNS).
MAX_RUNNING = 2


def running_payload(c) -> dict:
    """A running campaign when the person's spending is not known: the offer only, no progress."""
    return {"name": c.name, "type": c.type, "ends_on": c.ends_on.isoformat(),
            "sentence_bn": c.reward_text_bn.strip(), "progress_bn": None}


def campaign_payload(r: camp.CampaignResult) -> dict:
    c = r.campaign
    sentence = c.reward_text_bn.strip()  # said exactly as the admin wrote it
    progress = camp.progress_sentence_bn(c.basis, r.spent_inside, r.gap, r.result == camp.QUALIFIED)
    return {
        "name": c.name,
        "result": r.result,
        "type": c.type,
        "basis": c.basis,
        "threshold": num(c.threshold) if c.threshold is not None else None,
        "gap": num(r.gap) if c.basis == "cumulative" else None,
        "ends_on": c.ends_on.isoformat(),
        "sentence_bn": sentence,
        "progress_bn": progress,
    }


async def build_context(session: AsyncSession, roshod: RoshodSource, employee_id: str, branch_id: str,
                        now: datetime) -> dict:
    today = today_dhaka(now)
    credit = await roshod.get_credit(employee_id)
    btype = await buyer_type(roshod, employee_id)
    note = {"buyer_type": btype, "buyer_note": BUYER_NOTES[btype]} if btype else {}
    if not await spending_known(roshod, employee_id):
        # Credit lists without a spent amount: the credit given this month only.
        never = btype == "never"
        active = await camp.active_campaigns(session, branch_id, today)
        return {
            "pitch": camp.NEVER_SPENT if never else camp.CREDIT_REMINDER,
            "what_to_do": (GUIDE[camp.NEVER_SPENT] + " " if never else "") + NO_SPENDING_GUIDE,
            **note,
            "credit_this_month": num(credit.balance),
            "credit_this_month_text": f"{taka(credit.balance)} টাকা",
            "spending_known": False,
            "campaign": None,
            "already_qualified": [],
            "running_campaigns": [running_payload(c) for c in active[:MAX_RUNNING]],
            "other_offers_only_if_asked": False,
            "remember": "Credit is not free money: spending is deducted from salary; unspent credit stays in salary.",
        }
    all_purchases = await roshod.get_purchases(employee_id, EVER, today)
    first = month_start(today)
    spent_month = sum((p.amount for p in all_purchases if p.date >= first), Decimal(0))
    results, _ = await campaign_results(session, roshod, employee_id, branch_id, credit.balance, today)
    # Credit lists only know this month's total, so "nothing spent" is not "never shopped"
    # unless the admin marked them as never buying.
    month_only = not getattr(roshod, "knows_purchases", True)
    ever = bool(all_purchases) or (month_only and btype != "never") or btype in ("regular", "infrequent")
    pitch = camp.choose_pitch(ever, results)

    reachable = [r for r in results if r.result == camp.REACHABLE]
    qualified = [r for r in results if r.result == camp.QUALIFIED]
    context = {
        "pitch": pitch,
        "what_to_do": GUIDE[pitch],
        "credit_left": num(credit.balance),
        "credit_left_text": f"{taka(credit.balance)} টাকা",
        "spent_this_month": num(spent_month),
        "spent_this_month_text": f"{taka(spent_month)} টাকা",
        "spending_known": True,
        "ever_shopped": ever,
        **note,
        "campaign": campaign_payload(reachable[0]) if reachable else None,
        "already_qualified": [campaign_payload(r) for r in qualified],
        "running_campaigns": [campaign_payload(r) for r in results[:MAX_RUNNING]],
        "other_offers_only_if_asked": len(reachable) > 1,
        "remember": "Credit is not free money: spending is deducted from salary; unspent credit stays in salary.",
    }
    return context
