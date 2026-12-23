"""Post-call webhook from ElevenLabs (handoff section 13).

The ElevenLabs-Signature header is checked against the RAW body; anything invalid is
rejected. Saving is keyed by conversation_id, so a repeated event changes nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..services.calls import apply_conversation, apply_initiation_failure

router = APIRouter(tags=["webhooks"])
log = logging.getLogger("callia.webhook")

TOLERANCE_SECONDS = 30 * 60


def verify_signature(raw_body: bytes, header: str, secret: str, now: float | None = None) -> bool:
    if not header or not secret:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    timestamp, signature = parts.get("t"), parts.get("v0")
    if not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    if ts < (now or time.time()) - TOLERANCE_SECONDS:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@router.post("/webhooks/elevenlabs")
async def elevenlabs_webhook(request: Request, session: AsyncSession = Depends(get_session)) -> dict:
    raw = await request.body()
    if not verify_signature(raw, request.headers.get("ElevenLabs-Signature", ""), get_settings().elevenlabs_webhook_secret):
        raise HTTPException(status_code=401, detail={"code": "BAD_SIGNATURE", "message": "Invalid signature"})
    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail={"code": "BAD_JSON", "message": "Body is not JSON"})

    kind = event.get("type")
    data = event.get("data") or {}
    if kind == "post_call_transcription":
        call = await apply_conversation(session, data)
    elif kind == "call_initiation_failure":
        call = await apply_initiation_failure(session, data)
    else:
        return {"ok": True, "ignored": kind}
    await session.commit()
    if call is None:
        # Not one of ours (or not yet linked). Still 200, so ElevenLabs does not disable the webhook.
        log.info("webhook for unknown conversation")
    return {"ok": True}
