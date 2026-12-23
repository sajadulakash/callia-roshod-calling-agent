"""Step 1 of the loop: follow live calls (Twilio status), act on staff hang-ups,
and fetch conversations whose webhook never arrived.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import LIVE_STATUSES, Call
from app.services import app_settings
from app.services.calls import apply_conversation, apply_status, stale_without_webhook
from app.timeutil import now_utc
from app.voice.telephony import SimulatedTelephony, Telephony

log = logging.getLogger("callia.monitor")

# Phone results ElevenLabs reports for calls that never connected -> Twilio-style status.
PHONE_RESULTS = {"no_answer": "no-answer", "no-answer": "no-answer", "busy": "busy", "rejected": "busy",
                 "declined": "busy", "failed": "failed", "canceled": "canceled", "cancelled": "canceled"}
# Ring timeout is 40 s; a call still "initiated" well after that never connected.
NO_CONNECT_SECONDS = 120

# A live call older than this with no status update is closed as failed (stuck).
STUCK_EXTRA_SECONDS = 15 * 60


async def _finish_from_conversation(sm, telephony: Telephony, call_id, conversation_id: str, now: datetime) -> bool:
    """Close a live call from its ElevenLabs conversation once ElevenLabs has finished it."""
    try:
        data = await telephony.get_conversation(conversation_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("conversation check failed for %s: %s", call_id, exc)
        return False
    if not data:
        return False
    meta = data.get("metadata") or {}
    state = data.get("status")
    if state not in ("done", "failed"):
        # ElevenLabs can leave a call that never connected as "initiated" and put the phone
        # result (no_answer, busy, ...) in metadata.phone_call.call_result instead.
        result = str((meta.get("phone_call") or {}).get("call_result") or "").lower()
        twilio_like = PHONE_RESULTS.get(result)
        async with sm() as session:
            call = await session.get(Call, call_id, with_for_update=True)
            if call is None or call.status not in LIVE_STATUSES:
                return False
            changed = False
            if twilio_like:
                changed = await apply_status(session, call, twilio_like, f"elevenlabs:{result}", 0, now)
            elif state == "in-progress" and call.status == "ringing":
                changed = await apply_status(session, call, "in-progress", "elevenlabs:in-progress", None, now)
            elif state == "initiated" and not call.answered_at and call.dialled_at and \
                    (now - call.dialled_at).total_seconds() > NO_CONNECT_SECONDS:
                changed = await apply_status(session, call, "no-answer", "elevenlabs:never-connected", 0, now)
            await session.commit()
        return changed
    start, secs = meta.get("start_time_unix_secs"), meta.get("call_duration_secs")
    ended = datetime.fromtimestamp(start + (secs or 0), timezone.utc) if start else now
    talked = any(t.get("role") == "user" and t.get("message") for t in data.get("transcript") or [])
    async with sm() as session:
        call = await session.get(Call, call_id, with_for_update=True)
        if call is None or call.status not in LIVE_STATUSES:
            return False
        if not talked and not call.answered_at:
            await apply_status(session, call, "no-answer", f"elevenlabs:{data.get('status')}", 0, ended)
        else:
            call.answered_at = call.answered_at or call.dialled_at or ended
            call.ended_at = ended
            await apply_conversation(session, data, now)
        await session.commit()
    return True


async def monitor_live(sm: async_sessionmaker[AsyncSession], telephony: Telephony, now: datetime | None = None) -> int:
    now = now or now_utc()
    changed = 0
    async with sm() as session:
        s = await app_settings.load(session)
        rows = list(await session.scalars(select(Call).where(Call.status.in_(LIVE_STATUSES), Call.call_sid.is_not(None))))
    for row in rows:
        if row.hangup_by and getattr(telephony, "can_hangup", True):
            # Staff pressed Hang up. Repeating it is harmless if the API already did it.
            try:
                await telephony.hangup(row.call_sid)
            except Exception as exc:  # noqa: BLE001
                log.warning("hang up retry failed for %s: %s", row.id, exc)
        try:
            st = await telephony.get_status(row.call_sid)
        except Exception as exc:  # noqa: BLE001
            log.warning("status check failed for %s: %s", row.id, exc)
            continue
        if st is None and row.conversation_id and not isinstance(telephony, SimulatedTelephony):
            # No Twilio status (no Twilio details in .env): ask ElevenLabs whether the call is over.
            if await _finish_from_conversation(sm, telephony, row.id, row.conversation_id, now):
                changed += 1
                continue
        async with sm() as session:
            call = await session.get(Call, row.id, with_for_update=True)
            if call is None or call.status not in LIVE_STATUSES:
                continue
            if st is None:
                started = call.dialled_at or call.queued_at
                if (now - started).total_seconds() > s.max_call_seconds + STUCK_EXTRA_SECONDS:
                    await apply_status(session, call, "failed", "no status for too long", 0, now)
                    call.status_reason = "STATUS_UNKNOWN"
                    changed += 1
            elif await apply_status(session, call, st.status, st.raw, st.duration, now):
                changed += 1
            await session.commit()
            if call.status == "completed" and isinstance(telephony, SimulatedTelephony) and call.conversation_id:
                # Simulated calls have no webhook: save the fake conversation straight away.
                data = await telephony.get_conversation(call.conversation_id)
                if data:
                    await apply_conversation(session, data, now)
                    await session.commit()
    return changed


async def fetch_missing_webhooks(sm: async_sessionmaker[AsyncSession], telephony: Telephony,
                                 now: datetime | None = None) -> int:
    """Backup: a call ended over 5 minutes ago with no webhook -> fetch it from ElevenLabs."""
    now = now or now_utc()
    fixed = 0
    async with sm() as session:
        rows = await stale_without_webhook(session, now)
    for row in rows:
        try:
            data = await telephony.get_conversation(row.conversation_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not fetch conversation for %s: %s", row.id, exc)
            continue
        if not data or data.get("status") not in ("done", "failed", None):
            continue
        async with sm() as session:
            if await apply_conversation(session, data, now):
                fixed += 1
            await session.commit()
    return fixed


def heartbeat_info(now: datetime) -> dict:
    return {"at": now.isoformat()}


def older_than(dt: datetime | None, now: datetime, seconds: int) -> bool:
    return dt is None or now - dt > timedelta(seconds=seconds)
