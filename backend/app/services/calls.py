"""Queueing calls, applying call status, and saving what happened after a call."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import FINAL_STATUSES, LIVE_STATUSES, PRIORITY, Call, Callback, CallPermission
from ..phone import mask
from ..roshod.base import RoshodSource
from ..timeutil import now_utc
from . import audit, events, permissions
from .app_settings import AppSettings
from .eligibility import MESSAGES, Eligibility, check_eligibility, gather_facts

OUTCOMES = {"interested", "not_interested", "callback_requested", "do_not_call", "wrong_person", "dropped",
            "busy", "rude_ended", "off_topic_ended"}
# Outcomes saved by tools during the call win over the after-call analysis.
TOOL_OUTCOMES = {"callback_requested", "do_not_call", "wrong_person"}

# Twilio status -> our status (handoff section 9).
TWILIO_MAP = {
    "queued": "ringing",
    "initiated": "ringing",
    "ringing": "ringing",
    "in-progress": "in_progress",
    "completed": "completed",
    "no-answer": "no_answer",
    "busy": "declined",
    "canceled": "cancelled",
    "failed": "failed",
}

UNANSWERED_SUMMARY = {
    "no_answer": "ফোন ধরেননি।",
    "declined": "কল কেটে দিয়েছেন বা লাইন ব্যস্ত ছিল।",
    "failed": "কলটি করা যায়নি।",
    "cancelled": "কলটি বাতিল হয়েছে।",
    "ended_by_staff": "রোশদ স্টাফ কলটি শেষ করেছেন।",
}


def new_token() -> tuple[str, str]:
    """(token sent to ElevenLabs as secret__call_token, hash stored in the database)."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def queue_call(
    session: AsyncSession,
    roshod: RoshodSource,
    s: AppSettings,
    employee_id: str,
    source: str,
    now: datetime | None = None,
    queued_by: int | None = None,
    callback: Callback | None = None,
) -> tuple[Call | None, Eligibility]:
    """Check eligibility and add a queued call. The caller commits.

    A second request for the same employee fails with ALREADY_ACTIVE thanks to the
    one_active_call_per_employee index, even when two staff press "Call now" together.
    """
    now = now or now_utc()
    facts = await gather_facts(session, roshod, employee_id, now)
    branch = facts.employee.branch_id if facts.employee else None
    verdict = check_eligibility(facts, source, now, s.for_branch(branch))
    if not verdict.ok:
        return None, verdict
    employee = facts.employee
    assert employee is not None
    call = Call(
        id=uuid.uuid4(),
        employee_id=employee_id,
        employee_name=employee.name,
        phone_masked=mask(employee.phone),
        branch_id=employee.branch_id,
        source=source,
        priority=PRIORITY[source],
        callback_id=callback.id if callback else None,
        status="queued",
        queued_by=queued_by,
        queued_at=now,
    )
    try:
        async with session.begin_nested():
            session.add(call)
            await session.flush()
    except IntegrityError:
        return None, Eligibility(False, "ALREADY_ACTIVE", MESSAGES["ALREADY_ACTIVE"])
    await events.notify(session, "queue")
    return call, verdict


def map_twilio(raw_status: str, hangup_by: int | None) -> str:
    status = TWILIO_MAP.get(raw_status, "")
    if hangup_by and status in ("completed", "cancelled"):
        return "ended_by_staff"
    return status


async def apply_status(session: AsyncSession, call: Call, twilio_status: str, raw: str, duration: int | None,
                       now: datetime | None = None) -> bool:
    """Update a live call from Twilio's status. Returns True if something changed."""
    now = now or now_utc()
    new = map_twilio(twilio_status, call.hangup_by)
    if not new or new == call.status or call.status in FINAL_STATUSES:
        return False
    call.raw_status = raw
    if new == "in_progress":
        call.answered_at = call.answered_at or now
    if new in FINAL_STATUSES:
        call.ended_at = call.ended_at or now
        if call.answered_at and duration is None:
            duration = int((call.ended_at - call.answered_at).total_seconds())
        call.duration_secs = duration if call.answered_at else 0
        if new != "completed" and new != "ended_by_staff" and not call.summary_bn:
            call.summary_bn = UNANSWERED_SUMMARY.get(new)
        if new == "ended_by_staff" and not call.answered_at and not call.summary_bn:
            call.summary_bn = UNANSWERED_SUMMARY["ended_by_staff"]
        if call.callback_id:
            cb = await session.get(Callback, call.callback_id)
            if cb and cb.status == "scheduled":
                cb.status = "done"
    call.status = new
    await events.notify(session, "calls", "queue")
    return True


def _dc_value(results: dict, key: str):
    item = results.get(key)
    if isinstance(item, dict):
        return item.get("value")
    return item


async def apply_conversation(session: AsyncSession, data: dict, now: datetime | None = None) -> Call | None:
    """Save transcript, summary, outcome and cost from ElevenLabs. Safe to repeat (same conversation_id)."""
    now = now or now_utc()
    conversation_id = data.get("conversation_id")
    if not conversation_id:
        return None
    call = await session.scalar(select(Call).where(Call.conversation_id == conversation_id).with_for_update())
    if call is None:
        return None
    if call.transcript is not None and call.summary_bn and call.status in FINAL_STATUSES:
        return call  # already saved: a repeated webhook changes nothing

    transcript = [
        {
            "role": t.get("role"),
            "message": t.get("message") or "",
            "time_in_call_secs": t.get("time_in_call_secs"),
        }
        for t in (data.get("transcript") or [])
        if t.get("message")
    ]
    meta = data.get("metadata") or {}
    analysis = data.get("analysis") or {}
    results = analysis.get("data_collection_results") or {}

    call.transcript = transcript
    summary = (_dc_value(results, "summary_bn") or "").strip()
    call.summary_bn = summary or (analysis.get("transcript_summary") or "").strip() or call.summary_bn
    if meta.get("call_duration_secs") is not None and call.answered_at:
        call.duration_secs = int(meta["call_duration_secs"])
    if meta.get("cost") is not None:
        call.credits_used = int(meta["cost"])

    outcome = (_dc_value(results, "outcome") or "").strip().lower()
    if call.outcome not in TOOL_OUTCOMES:
        if outcome in OUTCOMES:
            call.outcome = outcome
        elif call.answered_at or transcript:
            call.outcome = call.outcome or "dropped"

    # A do-not-call request the tool missed still blocks all later calls.
    if _dc_value(results, "do_not_call_requested") in (True, "true", "True"):
        perm = await session.get(CallPermission, call.employee_id)
        if not (perm and perm.do_not_call):
            await permissions.set_do_not_call(
                session, call.employee_id, "Asked not to be called (found in the call transcript)", "callia"
            )
        call.outcome = "do_not_call"

    if call.status not in FINAL_STATUSES:
        # Webhook arrived before the status check: the call is over.
        call.status = "ended_by_staff" if call.hangup_by else "completed"
        call.ended_at = call.ended_at or now
        if not call.answered_at and transcript:
            call.answered_at = call.dialled_at or now
    await events.notify(session, "calls")
    return call


INITIATION_FAILURE = {"busy": "declined", "no-answer": "no_answer", "no_answer": "no_answer"}


async def apply_initiation_failure(session: AsyncSession, data: dict, now: datetime | None = None) -> Call | None:
    """The call never connected. Keep the exact Twilio details in raw_status."""
    now = now or now_utc()
    conversation_id = data.get("conversation_id")
    call = await session.scalar(select(Call).where(Call.conversation_id == conversation_id).with_for_update())
    if call is None or call.status in FINAL_STATUSES:
        return call
    reason = str(data.get("failure_reason") or "unknown")
    meta = data.get("metadata") or {}
    body = meta.get("body") if isinstance(meta, dict) else None
    sip = ""
    if isinstance(body, dict):
        sip = str(body.get("SipResponseCode") or body.get("sip_response_code") or "")
    call.raw_status = f"initiation_failure:{reason}" + (f" sip:{sip}" if sip else "")
    call.status = INITIATION_FAILURE.get(reason, "failed")
    call.status_reason = reason.upper().replace("-", "_")
    call.ended_at = now
    call.duration_secs = 0
    call.summary_bn = UNANSWERED_SUMMARY.get(call.status)
    if call.callback_id:
        cb = await session.get(Callback, call.callback_id)
        if cb and cb.status == "scheduled":
            cb.status = "done"
    await events.notify(session, "calls", "queue")
    return call


async def request_hangup(session: AsyncSession, call: Call, staff_id: int) -> None:
    """Mark who ended it. The caller asks Twilio to end the call after committing."""
    call.hangup_by = staff_id
    await audit.log(session, f"staff:{staff_id}", "call.hangup", str(call.id), {"status": call.status}, None)
    await events.notify(session, "calls")


async def cancel_queued(session: AsyncSession, call: Call, staff_id: int) -> None:
    call.status = "cancelled"
    call.status_reason = "CANCELLED_BY_STAFF"
    call.ended_at = now_utc()
    call.summary_bn = UNANSWERED_SUMMARY["cancelled"]
    await audit.log(session, f"staff:{staff_id}", "call.cancel", str(call.id), {"status": "queued"}, {"status": "cancelled"})
    await events.notify(session, "calls", "queue")


async def stale_without_webhook(session: AsyncSession, now: datetime, minutes: int = 5) -> list[Call]:
    """Answered calls that ended more than `minutes` ago with no transcript saved yet."""
    rows = await session.scalars(
        select(Call)
        .where(
            Call.status.in_(("completed", "ended_by_staff")),
            Call.conversation_id.is_not(None),
            Call.transcript.is_(None),
            Call.ended_at < now - timedelta(minutes=minutes),
            Call.ended_at > now - timedelta(days=2),
        )
        .limit(10)
    )
    return list(rows)


def live_statuses() -> tuple[str, ...]:
    return LIVE_STATUSES
