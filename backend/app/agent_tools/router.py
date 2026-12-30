"""Endpoints ElevenLabs calls during a phone call (handoff section 11).

Every request carries X-Tool-Secret (proves it is our agent) and X-Call-Token (identifies
the call). The employee and branch come from the call token, never from the AI.
Credit and campaign details are refused until identity is confirmed: the server enforces it.
"""

from __future__ import annotations

import asyncio
import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..models import LIVE_STATUSES, Call, ProductAlias
from ..roshod import get_source
from ..roshod.base import RoshodUnavailable
from ..services import app_settings, call_memory, callbacks, events, permissions, pitch, savings
from ..services.calls import hash_token
from ..timeutil import now_utc

router = APIRouter(prefix="/agent-tools", tags=["agent tools"])
log = logging.getLogger("callia.tools")

NOT_CONFIRMED = {"result": "IDENTITY_NOT_CONFIRMED", "say": "Do not mention credit, spending or offers."}
UNAVAILABLE = {"result": "UNAVAILABLE", "say": "Say you cannot check right now and suggest asking at the branch."}


async def current_call(
    session: AsyncSession = Depends(get_session),
    x_tool_secret: str = Header(default=""),
    x_call_token: str = Header(default=""),
) -> Call:
    secret = get_settings().agent_tool_secret
    if not secret or not hmac.compare_digest(x_tool_secret.encode(), secret.encode()):
        raise HTTPException(status_code=401, detail={"code": "BAD_TOOL_SECRET", "message": "Unauthorised"})
    if not x_call_token:
        raise HTTPException(status_code=401, detail={"code": "NO_CALL_TOKEN", "message": "Unknown call"})
    call = await session.scalar(
        select(Call).where(Call.token_hash == hash_token(x_call_token)).with_for_update()
    )
    if call is None or call.status not in LIVE_STATUSES:
        raise HTTPException(status_code=404, detail={"code": "CALL_NOT_LIVE", "message": "This call is not live"})
    if call.status == "ringing":
        # A tool call means someone is talking: the call has been answered.
        call.status = "in_progress"
        call.answered_at = call.answered_at or now_utc()
        await events.notify(session, "calls")
    return call


async def _with_timeout(coro):
    return await asyncio.wait_for(coro, timeout=get_settings().roshod_timeout_seconds)


async def _branch_prices(branch_id: str):
    """Today's prices at the caller's branch (kept for a few minutes; a cold load takes ~0.5 s)."""
    return await asyncio.wait_for(get_source().catalog(branch_id), timeout=get_settings().price_timeout_seconds)


@router.post("/confirm_identity")
async def confirm_identity(request: Request, call: Call = Depends(current_call),
                           session: AsyncSession = Depends(get_session)) -> dict:
    body = await _json(request)
    confirmed = body.get("confirmed") in (True, "true", "True", 1)
    get_source().prefetch(call.branch_id)  # prices are usually asked for next
    if not confirmed:
        await session.commit()
        return {"result": "NOT_CONFIRMED", "say": "Do not mention credit, spending, offers or any amount."}
    call.identity_ok = True
    past = await call_memory.memory(session, call.employee_id, call.id, now_utc(), call.source, call.callback_id)
    try:
        context = await _with_timeout(pitch.build_context(session, get_source(), call.employee_id, call.branch_id, now_utc()))
    except (RoshodUnavailable, asyncio.TimeoutError):
        await session.commit()
        return {"result": "CONFIRMED", **UNAVAILABLE, "past_calls": past}
    call.pitch = context["pitch"]
    await events.notify(session, "calls")
    await session.commit()
    discounts = await _ready_discounts(session, call.branch_id)
    return {"result": "CONFIRMED", **context, "past_calls": past, **discounts}


async def _aliases(session: AsyncSession) -> dict[str, list[str]]:
    aliases: dict[str, list[str]] = {}
    for product_id, alias in await session.execute(select(ProductAlias.product_id, ProductAlias.alias)):
        aliases.setdefault(product_id, []).append(alias)
    return aliases


async def _ready_discounts(session: AsyncSession, branch_id: str) -> dict:
    """Everyday items and top discounts for the confirmation reply, saving tool round trips.
    Waits at most 0.3 s: prices are normally loaded already (see live.prefetch_live_branches)."""
    try:
        prices = await asyncio.wait_for(asyncio.shield(get_source().catalog(branch_id)), timeout=0.3)
    except Exception:  # noqa: BLE001  (still loading or unavailable: Callia can call get_discounts)
        return {}
    out: dict = {}
    staples = savings.everyday_items(prices, await _aliases(session))
    if staples:
        out["everyday_items"] = staples
    top = savings.top_discounts(prices, limit=3)
    if top.get("result") == "OK":
        keep = ("name_bn", "mrp", "roshod_price", "discount_percent")
        out["today_discounts"] = [{k: i[k] for k in keep if k in i} for i in top["items"]]
    return out


@router.post("/lookup_products")
async def lookup_products(request: Request, call: Call = Depends(current_call),
                          session: AsyncSession = Depends(get_session)) -> dict:
    # Works without identity: shop prices are not personal.
    body = await _json(request)
    items = body.get("items") or []
    if isinstance(items, dict):
        items = [items]
    items = [i if isinstance(i, dict) else {"name": str(i)} for i in items]
    await session.commit()
    try:
        prices = await _branch_prices(call.branch_id)
    except (RoshodUnavailable, asyncio.TimeoutError):
        return UNAVAILABLE
    return savings.lookup(items, prices, await _aliases(session))


@router.post("/get_discounts")
async def get_discounts(call: Call = Depends(current_call), session: AsyncSession = Depends(get_session)) -> dict:
    # Works without identity: shop prices are not personal.
    await session.commit()
    try:
        prices = await _branch_prices(call.branch_id)
    except (RoshodUnavailable, asyncio.TimeoutError):
        return UNAVAILABLE
    return savings.top_discounts(prices)


@router.post("/get_credit")
async def get_credit(call: Call = Depends(current_call), session: AsyncSession = Depends(get_session)) -> dict:
    await session.commit()
    if not call.identity_ok:
        return NOT_CONFIRMED
    try:
        credit = await _with_timeout(get_source().get_credit(call.employee_id))
    except (RoshodUnavailable, asyncio.TimeoutError):
        return UNAVAILABLE
    from ..services.money import num, taka

    if not await pitch.spending_known(get_source(), call.employee_id):
        return {"result": "OK", "credit_this_month": num(credit.balance),
                "credit_this_month_text": f"{taka(credit.balance)} টাকা", "spending_known": False,
                "note": "Credit given this month. Spending is not known: never say how much is left."}
    return {"result": "OK", "credit_left": num(credit.balance), "credit_left_text": f"{taka(credit.balance)} টাকা"}


@router.post("/get_campaigns")
async def get_campaigns(call: Call = Depends(current_call), session: AsyncSession = Depends(get_session)) -> dict:
    if not call.identity_ok:
        await session.commit()
        return NOT_CONFIRMED
    from ..timeutil import today_dhaka

    if not await pitch.spending_known(get_source(), call.employee_id):
        from ..services import campaigns as camp

        active = await camp.active_campaigns(session, call.branch_id, today_dhaka())
        await session.commit()
        return {
            "result": "OK",
            "campaigns": [{"name": c.name, "type": c.type, "basis": c.basis, "threshold": float(c.threshold) if c.threshold is not None else None,
                           "discount_amount": float(c.discount_amount) if c.discount_amount else None,
                           "reward_bn": c.reward_text_bn, "ends_on": c.ends_on.isoformat()} for c in active],
            "note": "Spending is not known: say the offer and its condition only, never how close they are.",
        }
    try:
        credit = await _with_timeout(get_source().get_credit(call.employee_id))
        results, _ = await _with_timeout(
            pitch.campaign_results(session, get_source(), call.employee_id, call.branch_id, credit.balance, today_dhaka())
        )
    except (RoshodUnavailable, asyncio.TimeoutError):
        await session.commit()
        return UNAVAILABLE
    await session.commit()
    # Out-of-reach campaigns are not mentioned.
    shown = [pitch.campaign_payload(r) for r in results if r.result != "OUT_OF_REACH"]
    return {"result": "OK", "campaigns": shown, "note": "Mention only the first unless asked about others."}


@router.post("/schedule_callback")
async def schedule_callback(request: Request, call: Call = Depends(current_call),
                            session: AsyncSession = Depends(get_session)) -> dict:
    body = await _json(request)
    s = (await app_settings.load(session)).for_branch(call.branch_id)
    now = now_utc()
    minutes = body.get("minutes_from_now")
    try:
        due, moved = callbacks.compute_due(
            now, s,
            minutes_from_now=int(minutes) if minutes not in (None, "", 0, "0") else None,
            clock_time=body.get("clock_time") or None,
            day=body.get("day") or None,
        )
    except (callbacks.CallbackError, ValueError) as exc:
        await session.commit()
        return {"result": "NEED_TIME", "say": "Ask clearly what time to call back.", "detail": str(exc)}
    cb = await callbacks.schedule(session, call, due, body.get("words_used"))
    call.outcome = "callback_requested"
    await events.notify(session, "queue", "calls")
    await session.commit()
    return {
        "result": "SCHEDULED",
        "callback_id": cb.id,
        "time_bn": callbacks.time_bn(due, now),
        "moved_into_calling_hours": moved,
        "say": "Tell them this exact time, say goodbye and end the call.",
    }


@router.post("/mark_do_not_call")
async def mark_do_not_call(request: Request, call: Call = Depends(current_call),
                           session: AsyncSession = Depends(get_session)) -> dict:
    body = await _json(request)
    reason = str(body.get("reason") or "Asked on the call not to be called again")
    await permissions.set_do_not_call(session, call.employee_id, f"On call: {reason}", "callia")
    call.outcome = "do_not_call"
    await session.commit()
    return {"result": "SAVED", "say": "ঠিক আছে, আপনাকে আর ফোন করা হবে না। ধন্যবাদ। Then end the call."}


@router.post("/mark_wrong_person")
async def mark_wrong_person(request: Request, call: Call = Depends(current_call),
                            session: AsyncSession = Depends(get_session)) -> dict:
    body = await _json(request)
    wrong_number = body.get("wrong_number") in (True, "true", "True", 1)
    call.outcome = "wrong_person"
    call.identity_ok = False
    if wrong_number:
        # Not this employee's phone at all: stop calling it until staff check the number.
        await permissions.set_calling(
            session, [call.employee_id], False, "callia", reason="Wrong number (said on a call). Check the number."
        )
    await events.notify(session, "calls")
    await session.commit()
    return {"result": "SAVED", "say": "Apologise, say goodbye and end the call."}


async def _json(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}
