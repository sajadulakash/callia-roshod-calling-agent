"""WebSocket /api/ws/live: forwards PostgreSQL NOTIFY events to logged-in dashboards."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging

import asyncpg
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..config import get_settings
from ..db import asyncpg_dsn, sessionmaker
from ..models import StaffUser
from ..security import SESSION_COOKIE, read_session, session_valid
from ..services.events import CHANNEL

router = APIRouter()
log = logging.getLogger("callia.live")


class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._listen_forever())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _listen_forever(self) -> None:
        while True:
            conn = None
            try:
                conn = await asyncpg.connect(asyncpg_dsn(get_settings().database_url))
                queue: asyncio.Queue[str] = asyncio.Queue()
                await conn.add_listener(CHANNEL, lambda *args: queue.put_nowait(args[3]))
                while True:
                    payload = await queue.get()
                    await self.broadcast(payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("live listener stopped (%s); retrying", exc)
                await asyncio.sleep(3)
            finally:
                if conn is not None:
                    with contextlib.suppress(Exception):
                        await conn.close()

    async def broadcast(self, payload: str) -> None:
        for ws in list(self.clients):
            try:
                await ws.send_text(payload)
            except Exception:  # noqa: BLE001
                self.clients.discard(ws)


hub = Hub()


@router.websocket("/api/ws/live")
async def live(ws: WebSocket) -> None:
    # Refuse connections started by other websites (the browser sends the page's Origin).
    origin = ws.headers.get("origin", "")
    allowed = {f"http://{ws.headers.get('host', '')}", f"https://{ws.headers.get('host', '')}"}
    if get_settings().frontend_origin:
        allowed.add(get_settings().frontend_origin.rstrip("/"))
    if origin and origin.rstrip("/") not in allowed:
        await ws.close(code=4403)
        return
    data = read_session(ws.cookies.get(SESSION_COOKIE))
    if not data:
        await ws.close(code=4401)
        return
    async with sessionmaker()() as session:
        user = await session.get(StaffUser, data["uid"])
    if not session_valid(data, user):
        await ws.close(code=4401)
        return
    await ws.accept()
    hub.clients.add(ws)
    await ws.send_text(json.dumps({"type": "status"}))
    try:
        while True:
            await ws.receive_text()  # keep-alive pings from the browser; content ignored
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)
