"""Calling worker. Run EXACTLY one: it takes a PostgreSQL advisory lock and exits if another
worker already holds it.  Start with:  python -m worker.main
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import time

import asyncpg
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db import asyncpg_dsn, sessionmaker
from app.models import WorkerHeartbeat
from app.roshod import get_source
from app.services import credit_lists, pos_credit, recordings
from app.services.events import WAKE_CHANNEL
from app.timeutil import now_utc
from app.voice.telephony import get_telephony

from .dispatcher import Engine
from .monitor import fetch_missing_webhooks, monitor_live

log = logging.getLogger("callia.worker")

WORKER_LOCK_ID = 727000
LOOP_SECONDS = 1.5
BACKUP_FETCH_SECONDS = 60


async def heartbeat(info: dict) -> None:
    async with sessionmaker()() as session:
        stmt = insert(WorkerHeartbeat).values(id=1, beat_at=now_utc(), info=info)
        stmt = stmt.on_conflict_do_update(index_elements=[WorkerHeartbeat.id],
                                          set_={"beat_at": stmt.excluded.beat_at, "info": stmt.excluded.info})
        await session.execute(stmt)
        await session.commit()


PURGE_CHECK_SECONDS = 300
POS_SYNC_SECONDS = 3600


async def sync_pos_credit() -> None:
    """Spent credit and employee type from the POS (hourly)."""
    prices = pos_credit.prices_db(get_source())
    if prices is None:
        return
    try:
        async with sessionmaker()() as session:
            await pos_credit.sync(session, prices, now_utc())
            await session.commit()
    except Exception as exc:  # noqa: BLE001  never stop the calling loop for this
        log.warning("POS credit sync failed: %s", exc)


async def purge_old_credit_lists() -> None:
    """Credit is valid for one month: from the 1st, last month's lists are deleted."""
    async with sessionmaker()() as session:
        deleted = await credit_lists.purge_expired(session, now_utc())
        await session.commit()
    if deleted:
        log.info("Deleted %d employees from last month's credit lists.", deleted)


async def run() -> None:
    settings = get_settings()
    settings.check_safe()
    dsn = asyncpg_dsn(settings.database_url)

    lock_conn = await asyncpg.connect(dsn)
    if not await lock_conn.fetchval("SELECT pg_try_advisory_lock($1)", WORKER_LOCK_ID):
        log.error("Another worker is already running. Exiting.")
        await lock_conn.close()
        raise SystemExit(1)

    wake = asyncio.Event()
    await lock_conn.add_listener(WAKE_CHANNEL, lambda *args: wake.set())

    telephony = get_telephony(settings)
    engine = Engine(sessionmaker(), get_source(), telephony, settings)
    recovered = await engine.recover()
    log.info(
        "Worker started (telephony=%s, calls_enabled=%s). Marked %d unconfirmed starts as START_UNKNOWN.",
        settings.telephony, settings.calls_enabled, recovered,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    last_backup = 0.0
    last_purge = 0.0
    last_pos_sync = 0.0
    try:
        while not stop.is_set():
            started = time.monotonic()
            try:
                if time.monotonic() - last_purge > PURGE_CHECK_SECONDS:
                    await purge_old_credit_lists()
                    last_purge = time.monotonic()
                if time.monotonic() - last_pos_sync > POS_SYNC_SECONDS:
                    last_pos_sync = time.monotonic()
                    await sync_pos_credit()
                await monitor_live(sessionmaker(), telephony)
                await engine.promote_callbacks()
                await engine.fill_queue()
                await engine.dispatch()
                if time.monotonic() - last_backup > BACKUP_FETCH_SECONDS:
                    last_backup = time.monotonic()
                    await fetch_missing_webhooks(sessionmaker(), telephony)
                    await recordings.fetch_new(sessionmaker(), telephony)
                await heartbeat({"telephony": settings.telephony, "calls_enabled": settings.calls_enabled})
            except Exception:  # noqa: BLE001  keep the loop alive; the error is logged
                log.exception("worker loop error")
            wake.clear()
            remaining = max(0.1, LOOP_SECONDS - (time.monotonic() - started))
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(_first(wake.wait(), stop.wait()), timeout=remaining)
    finally:
        with contextlib.suppress(Exception):
            await lock_conn.execute("SELECT pg_advisory_unlock($1)", WORKER_LOCK_ID)
            await lock_conn.close()
        log.info("Worker stopped.")


async def _first(*aws) -> None:
    tasks = [asyncio.ensure_future(a) for a in aws]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run())


if __name__ == "__main__":
    main()
