"""Branches, status bar, overview, prices, campaigns, settings and the activity log."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..models import LIVE_STATUSES, Call, Campaign, StaffUser, WorkerHeartbeat
from ..roshod import get_source
from ..roshod.base import RoshodUnavailable
from ..schemas import CampaignIn, CampaignPatch, PreviewIn, iso, money
from ..security import current_user
from ..services import app_settings, attribution, audit, campaigns as camp, events, hours, usage
from ..timeutil import DHAKA, month_start, now_utc, today_dhaka
from .common import branch_names, branches, error, page_args, staff_names, unavailable

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])

WORKER_STALE_SECONDS = 15


@router.get("/branches")
async def list_branches():
    return [{"id": b.id, "name": b.name, "company": b.company} for b in await branches()]


async def worker_ok(session: AsyncSession) -> bool:
    beat = await session.get(WorkerHeartbeat, 1)
    return bool(beat and (now_utc() - beat.beat_at).total_seconds() < WORKER_STALE_SECONDS)


@router.get("/status")
async def status(session: AsyncSession = Depends(get_session)):
    s = await app_settings.load(session)
    settings = get_settings()
    now = now_utc()
    live = await session.scalar(select(func.count()).select_from(Call).where(Call.status.in_(LIVE_STATUSES)))
    try:
        roshod_ok = await get_source().ping()
    except Exception:  # noqa: BLE001
        roshod_ok = False
    branch_rows = []
    for b in await branches():
        bs = s.for_branch(b.id)
        open_now = hours.is_open(now, bs)
        branch_rows.append({
            "id": b.id,
            "name": b.name,
            "paused": s.branch_paused(b.id),
            "open_now": open_now,
            "next_opening": None if open_now else hours.next_opening(now, bs).isoformat(),
            "calling_hours": bs.calling_hours,
            "custom": sorted(k for k in (s.branch_overrides.get(b.id) or {})),
        })
    in_hours = hours.is_open(now, s)
    return {
        "master_switch": s.master_switch,
        "auto_calling": s.auto_calling,
        "calls_enabled": settings.calls_enabled,
        "telephony": settings.telephony,
        "in_hours": in_hours,
        "next_opening": None if in_hours else hours.next_opening(now, s).isoformat(),
        "calling_hours": s.calling_hours,
        "live_count": live or 0,
        "max_simultaneous_calls": s.max_simultaneous_calls,
        "worker_ok": await worker_ok(session),
        "roshod_ok": roshod_ok,
        "branches": branch_rows,
        **(await usage.summary(session, s)),
    }


def _range(from_: date | None, to: date | None) -> tuple[datetime, datetime, date, date]:
    to = to or today_dhaka()
    from_ = from_ or (to - timedelta(days=6))
    start = datetime.combine(from_, datetime.min.time(), DHAKA)
    end = datetime.combine(to + timedelta(days=1), datetime.min.time(), DHAKA)
    return start, end, from_, to


@router.get("/overview")
async def overview(from_: date | None = Query(default=None, alias="from"), to: date | None = None,
                   branch_id: str | None = None, session: AsyncSession = Depends(get_session)):
    start, end, d_from, d_to = _range(from_, to)
    stmt = select(Call).where(Call.queued_at >= start, Call.queued_at < end, Call.status != "queued")
    if branch_id:
        stmt = stmt.where(Call.branch_id == branch_id)
    rows = list(await session.scalars(stmt))
    dialled = [c for c in rows if c.dialled_at is not None]
    received = [c for c in dialled if c.answered_at is not None]
    talk = [c.duration_secs for c in received if c.duration_secs]
    outcomes = {k: 0 for k in ("interested", "not_interested", "callback_requested", "busy", "do_not_call",
                               "wrong_person", "rude_ended", "off_topic_ended", "dropped")}
    for c in received:
        if c.outcome in outcomes:
            outcomes[c.outcome] += 1
    by_day: dict[date, list[int]] = defaultdict(lambda: [0, 0])
    for c in dialled:
        day = c.queued_at.astimezone(DHAKA).date()
        by_day[day][0] += 1
        by_day[day][1] += 1 if c.answered_at else 0
    days, d = [], d_from
    while d <= d_to and len(days) < 400:
        days.append({"date": d.isoformat(), "calls": by_day[d][0], "received": by_day[d][1]})
        d += timedelta(days=1)

    s = await app_settings.load(session)
    try:
        spent = await attribution.credit_spent_after_calls(session, get_source(), start, end, branch_id, s.attribution_days)
    except RoshodUnavailable:
        spent = None
    return {
        "total_calls": len(dialled),
        "received": len(received),
        "declined": sum(1 for c in dialled if c.status == "declined"),
        "no_answer": sum(1 for c in dialled if c.status == "no_answer"),
        "failed": sum(1 for c in rows if c.status == "failed"),
        "avg_talk_secs": round(sum(talk) / len(talk)) if talk else 0,
        "credit_spent_after_calls": money(spent) if spent is not None else None,
        "attribution_note": (
            f"Spending in the {s.attribution_days} days after an answered call. "
            "Spending that followed a call. Not proof that the call caused it."
        ),
        "outcomes": outcomes,
        "by_day": days,
    }


@router.get("/prices")
async def prices(branch_id: str, search: str | None = None, page: int = 1, page_size: int = 50,
                 in_stock: bool = False):
    page, page_size = page_args(page, page_size)
    try:
        result = await get_source().list_prices(branch_id, search or None, page, page_size, in_stock=in_stock)
    except RoshodUnavailable:
        raise unavailable()
    items = []
    for p in result.items:
        rng = p.price_range
        items.append({
            "product_id": p.product_id, "product_code": p.product_code, "name_bn": p.name_bn, "name_en": p.name_en,
            "pack_size": p.pack_size, "mrp": money(p.mrp), "roshod_price": money(p.roshod_price),
            "saving": money(p.saving), "discount_pct": float(p.discount_pct) if p.discount_pct is not None else None,
            "price_source": p.price_source, "above_mrp": p.above_mrp,
            "price_from": money(rng[0]) if rng else None, "price_to": money(rng[1]) if rng else None,
            "qty_available": float(p.qty_available) if p.qty_available is not None else None,
            "offer_name": p.offer_name, "offer_ends": p.offer_ends.isoformat() if p.offer_ends else None,
            "available": p.available,
        })
    return {"items": items, "total": result.total, "page": page, "page_size": page_size}


def campaign_out(c: Campaign, names: dict[str, str], today: date) -> dict:
    return {
        "id": c.id, "name": c.name, "branch_id": c.branch_id, "branch_name": names.get(c.branch_id, c.branch_id),
        "type": c.type, "basis": c.basis, "threshold": money(c.threshold) if c.threshold is not None else None,
        "discount_amount": money(c.discount_amount) if c.discount_amount is not None else None,
        "reward_text_bn": c.reward_text_bn, "starts_on": c.starts_on.isoformat(), "ends_on": c.ends_on.isoformat(),
        "stopped_at": iso(c.stopped_at), "state": camp.campaign_state(c, today), "preview_bn": camp.preview(c),
    }


def _check_campaign(type_: str, basis: str, discount: Decimal | None, starts: date, ends: date,
                    threshold: Decimal | None = None) -> None:
    if ends < starts:
        raise error(400, "BAD_DATES", "The end date must be on or after the start date.")
    if type_ != "other" and not (threshold and threshold > 0):
        raise error(400, "SPEND_REQUIRED", "Enter the spend amount.")
    if type_ == "flat_discount" and not (discount and discount > 0):
        raise error(400, "DISCOUNT_REQUIRED", "A flat discount needs a discount amount above 0.")


@router.get("/campaigns")
async def list_campaigns(branch_id: str | None = None, state: str | None = None,
                         session: AsyncSession = Depends(get_session)):
    stmt = select(Campaign).order_by(Campaign.starts_on.desc(), Campaign.id.desc())
    if branch_id:
        stmt = stmt.where(Campaign.branch_id == branch_id)
    names, today = await branch_names(), today_dhaka()
    out = [campaign_out(c, names, today) for c in await session.scalars(stmt)]
    return [c for c in out if not state or c["state"] == state]


@router.post("/campaigns/preview")
async def preview(body: PreviewIn):
    return {"preview_bn": body.reward_text_bn.strip()}


@router.post("/campaigns")
async def create_campaign(body: CampaignIn, user: StaffUser = Depends(current_user),
                          session: AsyncSession = Depends(get_session)):
    _check_campaign(body.type, body.basis, body.discount_amount, body.starts_on, body.ends_on, body.threshold)
    if body.branch_id not in await branch_names():
        raise error(400, "BAD_BRANCH", "Choose a branch.")
    c = Campaign(**body.model_dump(), created_by=user.id)
    if c.type != "flat_discount":
        c.discount_amount = None
    session.add(c)
    await session.flush()
    await audit.log(session, audit.staff_actor(user), "campaign.create", str(c.id), None, body.model_dump())
    await events.notify(session, "campaigns")
    await session.commit()
    return campaign_out(c, await branch_names(), today_dhaka())


@router.patch("/campaigns/{campaign_id}")
async def update_campaign(campaign_id: int, body: CampaignPatch, user: StaffUser = Depends(current_user),
                          session: AsyncSession = Depends(get_session)):
    c = await session.get(Campaign, campaign_id, with_for_update=True)
    if c is None:
        raise error(404, "NOT_FOUND", "No such campaign.")
    if c.stopped_at is not None:
        raise error(409, "STOPPED", "This campaign was stopped and cannot be edited.")
    changes = body.model_dump(exclude_unset=True)
    old = {k: getattr(c, k) for k in changes}
    for k, v in changes.items():
        setattr(c, k, v)
    _check_campaign(c.type, c.basis, c.discount_amount, c.starts_on, c.ends_on, c.threshold)
    if c.type != "flat_discount":
        c.discount_amount = None
    await audit.log(session, audit.staff_actor(user), "campaign.update", str(c.id), old, changes)
    await events.notify(session, "campaigns")
    await session.commit()
    return campaign_out(c, await branch_names(), today_dhaka())


@router.post("/campaigns/{campaign_id}/stop")
async def stop_campaign(campaign_id: int, user: StaffUser = Depends(current_user),
                        session: AsyncSession = Depends(get_session)):
    c = await session.get(Campaign, campaign_id, with_for_update=True)
    if c is None:
        raise error(404, "NOT_FOUND", "No such campaign.")
    if c.stopped_at is None:
        c.stopped_at = now_utc()
        await audit.log(session, audit.staff_actor(user), "campaign.stop", str(c.id), None, {"stopped_at": c.stopped_at})
        await events.notify(session, "campaigns")
        await session.commit()
    return campaign_out(c, await branch_names(), today_dhaka())


@router.get("/settings")
async def get_app_settings(session: AsyncSession = Depends(get_session)):
    return (await app_settings.load(session)).as_dict()


@router.patch("/settings")
async def patch_settings(body: dict, user: StaffUser = Depends(current_user),
                         session: AsyncSession = Depends(get_session)):
    try:
        result = await app_settings.update(session, body, audit.staff_actor(user))
    except (ValueError, KeyError, TypeError) as exc:
        raise error(400, "BAD_SETTING", str(exc))
    await events.notify(session, "settings", "status")
    await events.wake_worker(session)
    await session.commit()
    return result.as_dict()
