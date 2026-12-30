"""Call recordings: after a call ends, its audio is downloaded from ElevenLabs and saved
under RECORDINGS_DIR (default: <project>/recordings/YYYY-MM/<call id>.mp3).
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import recordings_path
from ..models import Call, CallRecording
from ..timeutil import DHAKA, now_utc

log = logging.getLogger("callia.recordings")

LOOKBACK = timedelta(days=7)  # only recent calls are fetched
GIVE_UP_AFTER = timedelta(minutes=30)  # no audio by then: the call was not recorded
BATCH = 10
EXTENSIONS = {"audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/wav": ".wav", "audio/x-wav": ".wav",
              "audio/ogg": ".ogg", "audio/webm": ".webm"}


def file_for(rec: CallRecording) -> Path | None:
    if rec.status != "saved" or not rec.file_path:
        return None
    root = recordings_path().resolve()
    p = (root / rec.file_path).resolve()
    return p if p.is_relative_to(root) and p.is_file() else None


def _write(call_id: uuid.UUID, ended: datetime | None, data: bytes, content_type: str) -> str:
    month = (ended or now_utc()).astimezone(DHAKA).strftime("%Y-%m")
    rel = f"{month}/{call_id}{EXTENSIONS.get(content_type, '.mp3')}"
    path = recordings_path() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return rel


async def _save(session: AsyncSession, call_id, **values) -> None:
    values["updated_at"] = now_utc()
    stmt = insert(CallRecording).values(call_id=call_id, **values)
    stmt = stmt.on_conflict_do_update(index_elements=[CallRecording.call_id], set_=values)
    await session.execute(stmt)


async def fetch_new(sm: async_sessionmaker, telephony, now: datetime | None = None) -> int:
    """Download audio for recently ended calls. Returns how many were saved."""
    now = now or now_utc()
    get_audio = getattr(telephony, "get_audio", None)
    if get_audio is None:
        return 0
    async with sm() as session:
        rows = (await session.execute(
            select(Call.id, Call.conversation_id, Call.ended_at, CallRecording.attempts)
            .outerjoin(CallRecording, CallRecording.call_id == Call.id)
            .where(
                Call.conversation_id.is_not(None),
                Call.transcript.is_not(None),
                Call.ended_at.is_not(None),
                Call.ended_at >= now - LOOKBACK,
                or_(CallRecording.call_id.is_(None), CallRecording.status == "pending"),
            )
            .order_by(Call.ended_at.desc())
            .limit(BATCH)
        )).all()
    saved = 0
    for call_id, conversation_id, ended, attempts in rows:
        try:
            got = await get_audio(conversation_id)
        except Exception as exc:  # noqa: BLE001  try again on the next round
            log.warning("recording download failed for %s: %s", call_id, exc)
            continue
        async with sm() as session:
            if got:
                data, content_type = got
                rel = _write(call_id, ended, data, content_type)
                await _save(session, call_id, status="saved", file_path=rel, size_bytes=len(data),
                            content_type=content_type, attempts=(attempts or 0) + 1)
                saved += 1
            else:
                late = now - ended > GIVE_UP_AFTER
                await _save(session, call_id, status="missing" if late else "pending",
                            attempts=(attempts or 0) + 1)
            await session.commit()
    if saved:
        log.info("Saved %d call recording(s).", saved)
    return saved
