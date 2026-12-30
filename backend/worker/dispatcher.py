"""The calling engine's steps (handoff section 9): promote callbacks, fill the queue, dispatch.

Only this process starts calls. Each step uses short transactions; the database indexes
stop an employee from having two live or queued calls even if something races.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import LIVE_STATUSES, Call, Callback
from app.phone import mask
from app.roshod.base import RoshodSource, RoshodUnavailable
from app.services import app_settings, callbacks, events, hours, usage
from app.services.credit_lists import short_name, spoken_name
from app.services.calls import new_token, queue_call
from app.services.eligibility import MESSAGES, check_eligibility, gather_facts
from app.timeutil import now_utc, to_dhaka
from app.voice.telephony import StartFailed, StartUnknown, Telephony

log = logging.getLogger("callia.dispatch")

START_TIMEOUT_SECONDS = 20


class Engine:
    def __init__(self, sm: async_sessionmaker[AsyncSession], roshod: RoshodSource, telephony: Telephony,
                 settings: Settings) -> None:
        self.sm, self.roshod, self.telephony, self.settings = sm, roshod, telephony, settings
        self.roshod_down_until: float = 0.0
        self._fill_page = 1

    FILL_PAGE_SIZE = 100
    FILL_SCAN_PER_LOOP = 200

    # ---------- gates ----------
    def calls_allowed_by_config(self) -> bool:
        return self.settings.calls_enabled

    async def _gate(self, session: AsyncSession, now: datetime) -> app_settings.AppSettings | None:
        """Settings if new calls may start now, otherwise None."""
        if not self.calls_allowed_by_config():
            return None
        s = await app_settings.load(session)
        if not s.master_switch:
            return None
        if await usage.over_budget(session, s):
            return None  # this month's credit budget is used up
        # Calling hours are checked per branch (each branch can have its own).
        return s

    # ---------- 2. promote due callbacks ----------
    async def promote_callbacks(self, now: datetime | None = None) -> int:
        now = now or now_utc()
        promoted = 0
        async with self.sm() as session:
            if await self._gate(session, now) is None:
                return 0  # paused: due callbacks wait
            s = await app_settings.load(session)
            for cb in await callbacks.due_callbacks(session, now):
                bs = s.for_branch(cb.branch_id)
                if not bs.master_switch or not hours.is_open(now, bs):
                    continue  # this branch is paused or closed now: the callback waits
                active = await session.scalar(
                    select(func.count()).select_from(Call).where(
                        Call.callback_id == cb.id, Call.status.in_(("queued", *LIVE_STATUSES))
                    )
                )
                if active:
                    continue
                call, verdict = await queue_call(session, self.roshod, s, cb.employee_id, "callback", now, callback=cb)
                if call is not None:
                    promoted += 1
                elif verdict.reason == "ALREADY_ACTIVE":
                    continue  # try again when the other call is over
                elif verdict.reason == "DATA_UNAVAILABLE":
                    break
                else:
                    cb.status = "cancelled"
                    log.info("callback %s cancelled: %s", cb.id, verdict.reason)
            await events.notify(session, "queue")
            await session.commit()
        return promoted

    # ---------- 3. fill the queue with eligible employees ----------
    async def fill_queue(self, now: datetime | None = None, batch: int | None = None) -> int:
        now = now or now_utc()
        added = 0
        async with self.sm() as session:
            s = await self._gate(session, now)
            if s is None or not s.auto_calling:
                return 0
            # Outside production with real employee data, only the test numbers may be picked.
            test_only = not self.settings.is_production and self.settings.roshod_source != "sample"
            waiting = await session.scalar(
                select(func.count()).select_from(Call).where(Call.status == "queued", Call.source == "auto")
            ) or 0
            want = (batch or s.max_simultaneous_calls) - waiting
            if want <= 0:
                return 0
            try:
                # Look at a limited slice of employees per loop and carry on from there next
                # time, so a large company never makes one loop slow.
                checked = 0
                while added < want and checked < self.FILL_SCAN_PER_LOOP:
                    page = await self.roshod.list_employees(None, None, self._fill_page, self.FILL_PAGE_SIZE)
                    for employee in page.items:
                        checked += 1
                        if test_only and employee.phone not in self.settings.allowlist:
                            continue
                        facts = await gather_facts(session, self.roshod, employee.id, now, employee=employee)
                        if not check_eligibility(facts, "auto", now, s.for_branch(employee.branch_id)).ok:
                            continue
                        call, _ = await queue_call(session, self.roshod, s, employee.id, "auto", now)
                        if call is not None:
                            added += 1
                            if added >= want:
                                break
                    if self._fill_page * self.FILL_PAGE_SIZE >= page.total:
                        self._fill_page = 1  # wrapped around: start again from the first page
                        break
                    self._fill_page += 1
            except RoshodUnavailable:
                log.warning("Roshod unavailable while filling the queue")
            await session.commit()
        return added

    # ---------- 4. dispatch ----------
    async def live_count(self, session: AsyncSession) -> int:
        return await session.scalar(select(func.count()).select_from(Call).where(Call.status.in_(LIVE_STATUSES))) or 0

    async def dispatch(self, now: datetime | None = None) -> int:
        """Start queued calls while below the limit. Returns how many were started."""
        started = 0
        while True:
            result = await self._dispatch_one(now)
            if result is None:
                return started
            started += result

    async def _dispatch_one(self, now: datetime | None) -> int | None:
        """Handle the next queued call. None = nothing more to do now."""
        now = now or now_utc()
        async with self.sm() as session:
            s = await self._gate(session, now)
            if s is None:
                return None
            # Serialise dispatching so the live-call limit can never be overshot.
            await session.execute(select(func.pg_advisory_xact_lock(727001)))
            if await self.live_count(session) >= s.max_simultaneous_calls:
                return None
            candidates = list(await session.scalars(
                select(Call).where(Call.status == "queued").order_by(Call.priority, Call.queued_at)
                .limit(50).with_for_update(skip_locked=True)
            ))
            call = None
            for c in candidates:
                bs = s.for_branch(c.branch_id)
                if (bs.master_switch and hours.is_open(now, bs)) or c.source != "callback":
                    call = c  # a closed branch's auto / call-now call is cancelled below with the reason
                    break
                # A callback for a closed or paused branch waits; look at the next call.
            if call is None:
                return None
            s = s.for_branch(call.branch_id)

            # Fresh Roshod data and the same eligibility check again, just before dialling.
            facts = await gather_facts(session, self.roshod, call.employee_id, now, exclude_call_id=call.id)
            if facts.data_unavailable:
                log.warning("Roshod unavailable: not starting new calls")
                return None  # leave it queued; no new calls while Roshod is down
            verdict = check_eligibility(facts, call.source, now, s)
            if not verdict.ok:
                return await self._cancel(session, call, verdict.reason or "BLOCKED", now)
            phone = facts.employee.phone if facts.employee else None
            assert phone is not None
            if not self.settings.is_production and phone not in self.settings.allowlist and self.settings.telephony != "simulate":
                return await self._cancel(session, call, "NOT_ALLOWED_NUMBER", now)

            token, token_hash = new_token()
            call.status = "ringing"
            call.token_hash = token_hash
            call.dialled_at = now
            call.phone_masked = mask(phone)
            # Commit BEFORE calling the API: a crash now leaves "ringing without call_sid",
            # which is marked START_UNKNOWN on restart and never dialled twice.
            await events.notify(session, "calls", "queue")
            await session.commit()
            call_id = call.id
            variables = {
                "employee_name": spoken_name(facts.employee.name),
                "short_name": short_name(facts.employee.name),
                "honorific": facts.employee.honorific,
                "branch_name": await self._branch_name(facts.employee.branch_id),
                "local_time": to_dhaka(now).strftime("%A %H:%M"),
                "secret__call_token": token,
            }
            max_seconds = s.max_call_seconds

        try:
            result = await asyncio.wait_for(
                self.telephony.start_call(phone, variables, max_seconds), timeout=START_TIMEOUT_SECONDS
            )
        except (StartUnknown, asyncio.TimeoutError) as exc:
            await self._finish_start(call_id, "failed", "START_UNKNOWN", f"start unknown: {exc}")
            return 0
        except StartFailed as exc:
            await self._finish_start(call_id, "failed", "START_FAILED", str(exc)[:300])
            return 0
        except Exception as exc:  # noqa: BLE001
            log.exception("unexpected error starting a call")
            await self._finish_start(call_id, "failed", "START_UNKNOWN", f"error: {exc}"[:300])
            return 0

        async with self.sm() as session:
            call = await session.get(Call, call_id, with_for_update=True)
            if call is not None:
                call.conversation_id = result.conversation_id
                call.call_sid = result.call_sid
                await events.notify(session, "calls")
                await session.commit()
        log.info("call %s started", call_id)
        return 1

    async def _cancel(self, session: AsyncSession, call: Call, reason: str, now: datetime) -> int:
        call.status = "cancelled"
        call.status_reason = reason
        call.ended_at = now
        call.summary_bn = None
        call.raw_status = MESSAGES.get(reason, reason)
        if call.callback_id:
            cb = await session.get(Callback, call.callback_id)
            if cb and cb.status == "scheduled" and reason not in ("OUTSIDE_HOURS", "MASTER_OFF"):
                cb.status = "cancelled"
        await events.notify(session, "calls", "queue")
        await session.commit()
        log.info("queued call %s cancelled before dialling: %s", call.id, reason)
        return 0

    async def _finish_start(self, call_id, status: str, reason: str, raw: str) -> None:
        async with self.sm() as session:
            call = await session.get(Call, call_id, with_for_update=True)
            if call is None:
                return
            call.status = status
            call.status_reason = reason
            call.raw_status = raw
            call.ended_at = now_utc()
            call.duration_secs = 0
            call.summary_bn = "কলটি শুরু হয়েছে কিনা নিশ্চিত নয়; দেখে নিন।" if reason == "START_UNKNOWN" else "কলটি করা যায়নি।"
            await events.notify(session, "calls")
            await session.commit()
        log.warning("call %s %s: %s", call_id, reason, raw)

    _branch_cache: dict[str, str] = {}

    async def _branch_name(self, branch_id: str) -> str:
        if branch_id not in self._branch_cache:
            try:
                for b in await self.roshod.list_branches():
                    self._branch_cache[b.id] = b.name
            except RoshodUnavailable:
                pass
        return self._branch_cache.get(branch_id, "রশদ")

    # ---------- start-up recovery ----------
    async def recover(self) -> int:
        """A 'ringing' call with no call_sid after a restart may or may not be ringing: never redial it."""
        async with self.sm() as session:
            rows = list(await session.scalars(
                select(Call).where(Call.status == "ringing", Call.call_sid.is_(None)).with_for_update()
            ))
            for call in rows:
                call.status = "failed"
                call.status_reason = "START_UNKNOWN"
                call.raw_status = "worker restarted before the call was confirmed"
                call.ended_at = now_utc()
                call.duration_secs = 0
                call.summary_bn = "কলটি শুরু হয়েছে কিনা নিশ্চিত নয়; দেখে নিন।"
            if rows:
                await events.notify(session, "calls")
            await session.commit()
        return len(rows)
