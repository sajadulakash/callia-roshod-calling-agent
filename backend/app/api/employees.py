"""Employees: list with credit and eligibility, detail, calling on/off, do-not-call."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import Call, Callback, StaffUser
from ..phone import mask
from ..roshod import get_source
from ..roshod.base import Employee, RoshodUnavailable
from ..schemas import PermissionsIn, ReasonIn, call_out, callback_out, iso, money
from ..security import current_user
from ..services import app_settings, audit, permissions
from ..services.eligibility import Facts, check_eligibility, gather_facts
from ..services import credit_lists
from ..services.pitch import EVER, buyer_type, campaign_results, spending_known
from ..timeutil import now_utc, today_dhaka
from .common import branch_names, error, page_args, staff_names, unavailable

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


async def _last_call(session: AsyncSession, employee_id: str) -> dict | None:
    c = await session.scalar(
        select(Call).where(Call.employee_id == employee_id).order_by(Call.queued_at.desc()).limit(1)
    )
    return {"at": iso(c.ended_at or c.queued_at), "status": c.status, "outcome": c.outcome} if c else None


def _employee_out(e: Employee, facts: Facts, names: dict[str, str], last: dict | None, eligibility: dict) -> dict:
    return {
        "id": e.id,
        "name": e.name,
        "honorific": e.honorific,
        "phone_masked": mask(e.phone) if e.phone else "XXXXXXXXXXX",
        "branch_id": e.branch_id,
        "branch_name": names.get(e.branch_id, e.branch_id),
        "credit_left": money(facts.credit.balance) if facts.credit else None,
        "credit_added_month": money(facts.added_month),
        "spent_month": money(facts.spent_month),
        "percent_spent": facts.percent_spent,
        "calling_enabled": facts.calling_enabled,
        "do_not_call": facts.do_not_call,
        "dnc_reason": facts.dnc_reason,
        "last_call": last,
        "eligibility": eligibility,
    }


async def _row(session: AsyncSession, e: Employee, names: dict[str, str], s) -> dict:
    now = now_utc()
    facts = await gather_facts(session, get_source(), e.id, now, employee=e)
    verdict = check_eligibility(facts, "auto", now, s.for_branch(e.branch_id), ignore_global=True)
    elig = {"ok": verdict.ok, "reason": verdict.reason, "message": verdict.message}
    out = _employee_out(e, facts, names, await _last_call(session, e.id), elig)
    src = get_source()
    known = await spending_known(src, e.id)
    used = getattr(src, "used_pct_3m", None)
    out.update(spending_known=known, buyer_type=await buyer_type(src, e.id),
               used_pct_3m=await used(e.id) if used else None,
               editable=hasattr(src, "set_fields") and getattr(src, "knows_purchases", True) is False)
    if not known:
        out.update(spent_month=None, percent_spent=None)
    return out


@router.get("/employees")
async def list_employees(branch_id: str | None = None, search: str | None = None, page: int = 1,
                         page_size: int = 50, spent_from: float | None = None, spent_to: float | None = None,
                         session: AsyncSession = Depends(get_session)):
    page, page_size = page_args(page, page_size)
    spent_pct = (spent_from, spent_to) if spent_from is not None or spent_to is not None else None
    try:
        result = await get_source().list_employees(branch_id or None, search or None, page, page_size,
                                                   spent_pct=spent_pct)
    except RoshodUnavailable:
        raise unavailable()
    s = await app_settings.load(session)
    names = await branch_names()
    items = [await _row(session, e, names, s) for e in result.items]
    return {"items": items, "total": result.total, "page": page, "page_size": page_size,
            "spending_known": getattr(get_source(), "knows_purchases", True),
            "editable": getattr(get_source(), "knows_purchases", True) is False}


@router.get("/employees/{employee_id}")
async def employee_detail(employee_id: str, session: AsyncSession = Depends(get_session)):
    try:
        e = await get_source().get_employee(employee_id)
    except RoshodUnavailable:
        raise unavailable()
    if e is None:
        raise error(404, "NOT_FOUND", "No such employee.")
    s = await app_settings.load(session)
    names = await branch_names()
    out = await _row(session, e, names, s)
    today = today_dhaka()
    try:
        purchases = await get_source().get_purchases(employee_id, EVER, today)
        credit = await get_source().get_credit(employee_id)
        results, _ = await campaign_results(session, get_source(), employee_id, e.branch_id, credit.balance, today)
    except RoshodUnavailable:
        raise unavailable()
    staff = await staff_names(session)
    calls = await session.scalars(
        select(Call).where(Call.employee_id == employee_id).order_by(Call.queued_at.desc()).limit(50)
    )
    cbs = await session.scalars(
        select(Callback).where(Callback.employee_id == employee_id).order_by(Callback.due_at.desc()).limit(20)
    )
    details = getattr(get_source(), "details", None)
    out.update(
        list_details=await details(employee_id) if details else None,
        calls=[call_out(c, names, staff) for c in calls],
        callbacks=[callback_out(cb, names) for cb in cbs],
        purchases=[{"date": p.date.isoformat(), "amount": money(p.amount)} for p in sorted(purchases, key=lambda p: p.date, reverse=True)],
        campaigns=[
            {"campaign_id": r.campaign.id, "name": r.campaign.name, "result": r.result,
             "gap": money(r.gap) if r.campaign.basis == "cumulative" else None}
            for r in results
        ],
    )
    return out


@router.patch("/employees/permissions")
async def set_permissions(body: PermissionsIn, user: StaffUser = Depends(current_user),
                          session: AsyncSession = Depends(get_session)):
    ids = list(dict.fromkeys(i.strip() for i in body.employee_ids if i.strip()))
    updated = await permissions.set_calling(session, ids, body.calling_enabled, audit.staff_actor(user))
    await session.commit()
    return {"updated": updated}


@router.post("/employees/{employee_id}/do-not-call")
async def add_dnc(employee_id: str, body: ReasonIn, user: StaffUser = Depends(current_user),
                  session: AsyncSession = Depends(get_session)):
    await permissions.set_do_not_call(session, employee_id, body.reason, audit.staff_actor(user))
    await session.commit()
    return {"ok": True}


@router.delete("/employees/{employee_id}/do-not-call")
async def remove_dnc(employee_id: str, request: Request, user: StaffUser = Depends(current_user),
                     session: AsyncSession = Depends(get_session)):
    try:
        body = ReasonIn.model_validate(await request.json())
    except Exception:  # noqa: BLE001
        raise error(400, "REASON_REQUIRED", "Give a reason for removing do-not-call.")
    await permissions.remove_do_not_call(session, employee_id, body.reason, audit.staff_actor(user))
    await session.commit()
    return {"ok": True}


async def gather(*aws):
    return await asyncio.gather(*aws)


@router.patch("/employees/{employee_id}")
async def edit_employee(employee_id: str, body: dict, user: StaffUser = Depends(current_user),
                        session: AsyncSession = Depends(get_session)):
    """Set spent credit (blank = unknown) and/or employee type (blank = not set). Credit lists only."""
    values: dict = {}
    if "spent_amount" in body:
        raw = body["spent_amount"]
        if raw in (None, ""):
            values["spent_amount"] = None
        else:
            try:
                amount = round(float(raw), 2)
            except (TypeError, ValueError):
                raise error(400, "BAD_AMOUNT", "Spent credit must be a number.")
            if amount < 0 or amount > 10_000_000:
                raise error(400, "BAD_AMOUNT", "Spent credit must be 0 or more.")
            from decimal import Decimal

            values["spent_amount"] = Decimal(str(amount))
    if "buyer_type" in body:
        raw = body["buyer_type"]
        if raw in (None, ""):
            values["buyer_type"] = None
        elif raw in credit_lists.BUYER_TYPES:
            values["buyer_type"] = raw
        else:
            raise error(400, "BAD_TYPE", "Unknown employee type.")
    if not values:
        raise error(400, "NOTHING_TO_SAVE", "Nothing to save.")
    fn = getattr(get_source(), "set_fields", None)
    if fn is None or not await fn(employee_id, values):
        raise error(404, "NOT_FOUND", "Only employees on an uploaded credit list can be edited.")
    await audit.log(session, audit.staff_actor(user), "employee.edit", employee_id, None,
                    {k: (str(v) if v is not None else None) for k, v in values.items()})
    await session.commit()
    return await employee_detail(employee_id, session)
