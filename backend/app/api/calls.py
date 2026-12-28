"""Calls: live, call now, hang up, cancel, history; the queue and callbacks."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from io import BytesIO

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..models import LIVE_STATUSES, STATUS_LABELS, Call, Callback, StaffUser
from ..roshod import get_source
from ..schemas import CallbackPatch, CallNowIn, call_out, callback_out
from ..security import current_user
from ..services import app_settings, audit, events, hours
from ..services.calls import apply_status, cancel_queued, queue_call, request_hangup
from ..timeutil import DHAKA, now_utc
from ..voice.telephony import HangupUnavailable, get_telephony
from .common import branch_names, error, page_args, staff_names

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


async def _get_call(session: AsyncSession, call_id: str, lock: bool = False) -> Call:
    try:
        cid = uuid.UUID(call_id)
    except ValueError:
        raise error(404, "NOT_FOUND", "No such call.")
    stmt = select(Call).where(Call.id == cid)
    if lock:
        stmt = stmt.with_for_update()
    call = await session.scalar(stmt)
    if call is None:
        raise error(404, "NOT_FOUND", "No such call.")
    return call


@router.get("/calls/live")
async def live_calls(branch_id: str | None = None, session: AsyncSession = Depends(get_session)):
    stmt = select(Call).where(Call.status.in_(LIVE_STATUSES)).order_by(Call.dialled_at)
    if branch_id:
        stmt = stmt.where(Call.branch_id == branch_id)
    names, staff = await branch_names(), await staff_names(session)
    return [call_out(c, names, staff) for c in await session.scalars(stmt)]


@router.post("/calls")
async def call_now(body: CallNowIn, user: StaffUser = Depends(current_user),
                   session: AsyncSession = Depends(get_session)):
    s = await app_settings.load(session)
    call, verdict = await queue_call(session, get_source(), s, body.employee_id.strip(), "call_now", queued_by=user.id)
    if call is None:
        status = 503 if verdict.reason == "DATA_UNAVAILABLE" else 409
        raise error(status, verdict.reason or "BLOCKED", verdict.message or "This call is not allowed.")
    await audit.log(session, audit.staff_actor(user), "call.call_now", body.employee_id, None,
                    {"call_id": str(call.id), "warnings": [w["code"] for w in verdict.warnings]})
    await events.wake_worker(session)
    await session.commit()
    return {"call": call_out(call, await branch_names()), "warnings": verdict.warnings}


@router.post("/calls/{call_id}/hangup")
async def hangup(call_id: str, user: StaffUser = Depends(current_user), session: AsyncSession = Depends(get_session)):
    call = await _get_call(session, call_id, lock=True)
    if call.status not in LIVE_STATUSES:
        raise error(409, "NOT_LIVE", "This call is not live any more.")
    await request_hangup(session, call, user.id)
    await session.commit()
    settings = get_settings()
    if call.call_sid and settings.telephony == "elevenlabs":
        # Ends both ringing and answered calls. The worker also repeats this if it fails here.
        try:
            await get_telephony(settings).hangup(call.call_sid)
        except HangupUnavailable:
            # No Twilio details: the line cannot be cut from here. Close it on the dashboard so
            # nothing waits on it; the phone stops ringing by itself (ring timeout).
            locked = await _get_call(session, call_id, lock=True)
            await apply_status(session, locked, "completed", "dashboard:hangup-no-twilio", None)
            await session.commit()
        except Exception as exc:  # noqa: BLE001
            raise error(502, "HANGUP_FAILED", f"Could not end the call: {exc}")
    await events.wake_worker(session)
    await session.commit()
    return call_out(call, await branch_names(), await staff_names(session))


@router.post("/calls/{call_id}/cancel")
async def cancel(call_id: str, user: StaffUser = Depends(current_user), session: AsyncSession = Depends(get_session)):
    call = await _get_call(session, call_id, lock=True)
    if call.status != "queued":
        raise error(409, "NOT_QUEUED", "Only waiting calls can be cancelled. Use Hang up for live calls.")
    await cancel_queued(session, call, user.id)
    await session.commit()
    return call_out(call, await branch_names())


def _day_bounds(day: date, end: bool = False) -> datetime:
    d = day + timedelta(days=1) if end else day
    return datetime.combine(d, datetime.min.time(), DHAKA)


def _history_query(branch_id, status, outcome, search, from_, to):
    stmt = select(Call)
    if branch_id:
        stmt = stmt.where(Call.branch_id == branch_id)
    if status:
        stmt = stmt.where(Call.status == status)
    if outcome:
        stmt = stmt.where(Call.outcome == outcome)
    if search:
        like = f"%{search.strip()}%"
        stmt = stmt.where(or_(Call.employee_name.ilike(like), Call.employee_id.ilike(like), Call.summary_bn.ilike(like)))
    if from_:
        stmt = stmt.where(Call.queued_at >= _day_bounds(from_))
    if to:
        stmt = stmt.where(Call.queued_at < _day_bounds(to, end=True))
    return stmt


@router.get("/calls")
async def history(
    branch_id: str | None = None,
    status: str | None = None,
    outcome: str | None = None,
    search: str | None = None,
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = None,
    page: int = 1,
    page_size: int = 50,
    session: AsyncSession = Depends(get_session),
):
    page, page_size = page_args(page, page_size)
    stmt = _history_query(branch_id, status, outcome, search, from_, to)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = await session.scalars(stmt.order_by(Call.queued_at.desc()).offset((page - 1) * page_size).limit(page_size))
    names, staff = await branch_names(), await staff_names(session)
    return {"items": [call_out(c, names, staff) for c in rows], "total": total or 0, "page": page, "page_size": page_size}


EXPORT_LIMIT = 50000
EXPORT_HEADERS = ["Date", "Time", "Employee", "Employee ID", "Phone", "Branch", "Started by", "Status",
                  "Outcome", "Duration (s)", "Credits used", "Summary"]
SOURCE_LABELS = {"call_now": "Call now", "callback": "Callback", "auto": "Automatic"}
OUTCOME_LABELS = {
    "interested": "Interested", "not_interested": "Not interested", "callback_requested": "Asked for a callback",
    "do_not_call": "Do not call", "wrong_person": "Wrong person", "dropped": "Call dropped", "busy": "Busy",
    "rude_ended": "Ended: rude", "off_topic_ended": "Ended: joking",
}


@router.get("/calls/export")
async def export_history(
    branch_id: str | None = None,
    status: str | None = None,
    outcome: str | None = None,
    search: str | None = None,
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = None,
    session: AsyncSession = Depends(get_session),
):
    """The filtered call history as an Excel file (same filters as the list, all pages)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    stmt = _history_query(branch_id, status, outcome, search, from_, to)
    rows = await session.scalars(stmt.order_by(Call.queued_at.desc()).limit(EXPORT_LIMIT))
    names = await branch_names()
    wb = Workbook()
    ws = wb.active
    ws.title = "Calls"
    ws.append(EXPORT_HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for c in rows:
        when = (c.dialled_at or c.queued_at).astimezone(DHAKA)
        ws.append([
            when.date(), when.strftime("%H:%M"), c.employee_name, c.employee_id, c.phone_masked,
            names.get(c.branch_id, c.branch_id), SOURCE_LABELS.get(c.source, c.source),
            STATUS_LABELS.get(c.status, c.status), OUTCOME_LABELS.get(c.outcome, c.outcome or ""),
            c.duration_secs, c.credits_used, c.summary_bn or "",
        ])
    for col, width in zip("ABCDEFGHIJKL", (12, 7, 24, 16, 15, 28, 11, 14, 15, 12, 12, 80)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        row[0].number_format = "yyyy-mm-dd"
        row[11].alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"call-history-{from_ or 'all'}-to-{to or now_utc().astimezone(DHAKA).date()}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/calls/{call_id}")
async def call_detail(call_id: str, session: AsyncSession = Depends(get_session)):
    call = await _get_call(session, call_id)
    out = call_out(call, await branch_names(), await staff_names(session))
    out["transcript"] = call.transcript or []
    return out


@router.get("/queue")
async def queue(branch_id: str | None = None, session: AsyncSession = Depends(get_session)):
    """Waiting calls in dialling order, then scheduled callbacks by due time."""
    calls = select(Call).where(Call.status == "queued").order_by(Call.priority, Call.queued_at)
    cbs = select(Callback).where(Callback.status == "scheduled").order_by(Callback.due_at)
    if branch_id:
        calls = calls.where(Call.branch_id == branch_id)
        cbs = cbs.where(Callback.branch_id == branch_id)
    names = await branch_names()
    items = []
    for i, c in enumerate(await session.scalars(calls), start=1):
        o = call_out(c, names)
        items.append({**o, "kind": "call", "position": i, "priority": c.priority, "due_at": None,
                      "requested_text": None})
    for cb in await session.scalars(cbs):
        o = callback_out(cb, names)
        items.append({**o, "kind": "callback", "position": None, "source": "callback", "priority": 1,
                      "queued_at": o["created_at"]})
    return {"items": items}


@router.patch("/callbacks/{callback_id}")
async def reschedule(callback_id: int, body: CallbackPatch, user: StaffUser = Depends(current_user),
                     session: AsyncSession = Depends(get_session)):
    cb = await session.get(Callback, callback_id, with_for_update=True)
    if cb is None or cb.status != "scheduled":
        raise error(404, "NOT_FOUND", "This callback is no longer scheduled.")
    wanted = body.due_at if body.due_at.tzinfo else body.due_at.replace(tzinfo=DHAKA)
    if wanted < now_utc() - timedelta(minutes=1):
        raise error(400, "IN_THE_PAST", "Choose a time in the future.")
    s = (await app_settings.load(session)).for_branch(cb.branch_id)
    due = hours.next_opening(wanted, s)
    old = cb.due_at
    cb.due_at = due
    await audit.log(session, audit.staff_actor(user), "callback.reschedule", str(cb.id), {"due_at": old}, {"due_at": due})
    await events.notify(session, "queue")
    await session.commit()
    return {"id": cb.id, "due_at": due.isoformat(), "moved": due != wanted}


@router.post("/callbacks/{callback_id}/cancel")
async def cancel_callback(callback_id: int, user: StaffUser = Depends(current_user),
                          session: AsyncSession = Depends(get_session)):
    cb = await session.get(Callback, callback_id, with_for_update=True)
    if cb is None or cb.status != "scheduled":
        raise error(404, "NOT_FOUND", "This callback is no longer scheduled.")
    cb.status = "cancelled"
    await audit.log(session, audit.staff_actor(user), "callback.cancel", str(cb.id), {"status": "scheduled"},
                    {"status": "cancelled"})
    await events.notify(session, "queue")
    await session.commit()
    return callback_out(cb, await branch_names())
