"""Starting, checking and ending calls.

ElevenLabsTelephony: real calls (ElevenLabs starts them through Twilio; Twilio reports status
and hangs up). SimulatedTelephony: fake calls that never leave this computer, for testing
the queue, limits and dashboard without spending credits.
"""

from __future__ import annotations

import asyncio
import itertools
import time
import uuid
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from ..config import OLD_AGENT_IDS, Settings

ELEVENLABS_OUTBOUND = "https://api.elevenlabs.io/v1/convai/twilio/outbound-call"
ELEVENLABS_CONVERSATION = "https://api.elevenlabs.io/v1/convai/conversations/{id}"
TWILIO_CALL = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls/{call_sid}.json"


class StartUnknown(Exception):
    """The start request timed out: the phone may already be ringing. Never retry automatically."""


class StartFailed(Exception):
    """ElevenLabs refused to start the call (nothing is ringing)."""


@dataclass
class Started:
    conversation_id: str | None
    call_sid: str | None


@dataclass
class Status:
    status: str  # Twilio status: queued, ringing, in-progress, completed, busy, failed, no-answer, canceled
    raw: str
    duration: int | None = None


class Telephony(Protocol):
    async def start_call(self, to_number: str, dynamic_variables: dict, max_call_seconds: int) -> Started: ...
    async def get_status(self, call_sid: str) -> Status | None: ...
    async def hangup(self, call_sid: str) -> None: ...
    async def get_conversation(self, conversation_id: str) -> dict | None: ...
    async def get_audio(self, conversation_id: str) -> tuple[bytes, str] | None: ...


# How long a call may ring before it is given up. Kept short: when someone rejects a call,
# international routes into Bangladesh often re-ring the phone until this runs out.
RING_SECONDS = 25


class HangupUnavailable(RuntimeError):
    """The phone line cannot be ended from here (no Twilio details)."""


class ElevenLabsTelephony:
    def __init__(self, settings: Settings) -> None:
        if settings.elevenlabs_agent_id in OLD_AGENT_IDS:
            raise RuntimeError("Refusing to call with the OLD shopkeeper agent.")
        self.s = settings

    async def start_call(self, to_number: str, dynamic_variables: dict, max_call_seconds: int) -> Started:
        body = {
            "agent_id": self.s.elevenlabs_agent_id,
            "agent_phone_number_id": self.s.elevenlabs_phone_number_id,
            "to_number": to_number,
            "conversation_initiation_client_data": {
                "dynamic_variables": dynamic_variables,
                "conversation_config_override": {"conversation": {"max_duration_seconds": max_call_seconds}},
            },
            "call_recording_enabled": True,
            "telephony_call_config": {"ringing_timeout_secs": RING_SECONDS, "twilio_call_recording_enabled": False},
        }
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.post(ELEVENLABS_OUTBOUND, json=body, headers={"xi-api-key": self.s.elevenlabs_api_key})
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise StartUnknown(str(exc)) from exc
        if r.status_code >= 500:
            raise StartUnknown(f"HTTP {r.status_code}")
        data = r.json() if r.content else {}
        if r.status_code >= 400 or not data.get("success", False):
            detail = data.get("message") or data.get("detail") or r.text[:200]
            raise StartFailed(f"HTTP {r.status_code}: {detail}")
        return Started(data.get("conversation_id"), data.get("callSid") or data.get("call_sid"))

    def _twilio_auth(self) -> tuple[str, str]:
        return (self.s.twilio_account_sid, self.s.twilio_auth_token)

    async def get_status(self, call_sid: str) -> Status | None:
        if not (self.s.twilio_account_sid and self.s.twilio_auth_token):
            return None
        url = TWILIO_CALL.format(sid=self.s.twilio_account_sid, call_sid=call_sid)
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(url, auth=self._twilio_auth())
        if r.status_code != 200:
            return None
        data = r.json()
        duration = int(data["duration"]) if data.get("duration") not in (None, "") else None
        return Status(data.get("status", ""), f"twilio:{data.get('status')}", duration)

    @property
    def can_hangup(self) -> bool:
        return bool(self.s.twilio_account_sid and self.s.twilio_auth_token)

    async def hangup(self, call_sid: str) -> None:
        if not self.can_hangup:
            raise HangupUnavailable("Hang up needs TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in .env.")
        url = TWILIO_CALL.format(sid=self.s.twilio_account_sid, call_sid=call_sid)
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(url, data={"Status": "completed"}, auth=self._twilio_auth())
            if r.status_code < 400 and (r.json() or {}).get("status") in ("queued", "ringing"):
                # A call that is still ringing must be cancelled, not completed.
                r = await client.post(url, data={"Status": "canceled"}, auth=self._twilio_auth())
        if r.status_code >= 400:
            raise RuntimeError(f"Twilio could not end the call (HTTP {r.status_code}).")

    async def get_conversation(self, conversation_id: str) -> dict | None:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(
                ELEVENLABS_CONVERSATION.format(id=conversation_id), headers={"xi-api-key": self.s.elevenlabs_api_key}
            )
        return r.json() if r.status_code == 200 else None

    async def get_audio(self, conversation_id: str) -> tuple[bytes, str] | None:
        """The call's audio (both sides), or None while ElevenLabs has none for it."""
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.get(
                ELEVENLABS_CONVERSATION.format(id=conversation_id) + "/audio",
                headers={"xi-api-key": self.s.elevenlabs_api_key},
            )
        if r.status_code == 200 and r.content:
            return r.content, r.headers.get("content-type", "audio/mpeg").split(";")[0]
        if r.status_code in (404, 422):
            return None
        raise RuntimeError(f"ElevenLabs audio HTTP {r.status_code}")


@dataclass
class _SimCall:
    to: str
    started: float
    variables: dict
    ended: str | None = None
    script: list[tuple[float, str]] = field(default_factory=list)


class SimulatedTelephony:
    """Pretends to call. Ringing 3 s, talking 12 s, then completed. Numbers ending in 9 do not answer."""

    RING_SECONDS = 3.0
    TALK_SECONDS = 12.0
    _ids = itertools.count(1)

    def __init__(self) -> None:
        self.calls: dict[str, _SimCall] = {}
        self.started_numbers: list[str] = []

    async def start_call(self, to_number: str, dynamic_variables: dict, max_call_seconds: int) -> Started:
        await asyncio.sleep(0)
        n = next(self._ids)
        sid = f"SIM-CA{n:06d}-{uuid.uuid4().hex[:6]}"
        conv = f"sim_conv_{n:06d}_{uuid.uuid4().hex[:6]}"
        self.calls[sid] = _SimCall(to_number, time.monotonic(), dynamic_variables)
        self.calls[sid].conversation_id = conv  # type: ignore[attr-defined]
        self.started_numbers.append(to_number)
        return Started(conv, sid)

    async def get_status(self, call_sid: str) -> Status | None:
        call = self.calls.get(call_sid)
        if call is None:
            return None
        if call.ended:
            return Status(call.ended, f"sim:{call.ended}", int(time.monotonic() - call.started))
        elapsed = time.monotonic() - call.started
        if elapsed < self.RING_SECONDS:
            return Status("ringing", "sim:ringing")
        if call.to.endswith("9"):
            call.ended = "no-answer"
            return Status("no-answer", "sim:no-answer")
        if elapsed < self.RING_SECONDS + self.TALK_SECONDS:
            return Status("in-progress", "sim:in-progress")
        call.ended = "completed"
        return Status("completed", "sim:completed", int(self.TALK_SECONDS))

    async def hangup(self, call_sid: str) -> None:
        call = self.calls.get(call_sid)
        if call and not call.ended:
            elapsed = time.monotonic() - call.started
            call.ended = "completed" if elapsed >= self.RING_SECONDS else "canceled"

    async def get_conversation(self, conversation_id: str) -> dict | None:
        for sid, call in self.calls.items():
            if getattr(call, "conversation_id", None) == conversation_id and call.ended == "completed":
                name = call.variables.get("employee_name", "")
                return {
                    "conversation_id": conversation_id,
                    "status": "done",
                    "transcript": [
                        {"role": "agent", "message": f"আসসালামু আলাইকুম! রশদ থেকে ক্যালিয়া বলছি। {call.variables.get('short_name', name)} বলছেন?", "time_in_call_secs": 0},
                        {"role": "user", "message": "জি, বলেন।", "time_in_call_secs": 4},
                        {"role": "agent", "message": "এটা একটা পরীক্ষামূলক কল, আসল কোনো কল হয়নি।", "time_in_call_secs": 6},
                    ],
                    "metadata": {"call_duration_secs": int(self.TALK_SECONDS), "cost": 0},
                    "analysis": {
                        "data_collection_results": {
                            "summary_bn": {"value": "পরীক্ষামূলক (সিমুলেটেড) কল। কোনো আসল ফোন করা হয়নি।"},
                            "outcome": {"value": "interested"},
                            "do_not_call_requested": {"value": False},
                        }
                    },
                }
        return None

    async def get_audio(self, conversation_id: str) -> tuple[bytes, str] | None:
        return None  # simulated calls have no sound


_telephony: Telephony | None = None


def get_telephony(settings: Settings) -> Telephony:
    global _telephony
    if _telephony is None:
        _telephony = ElevenLabsTelephony(settings) if settings.telephony == "elevenlabs" else SimulatedTelephony()
    return _telephony


def set_telephony(t: Telephony | None) -> None:
    """For tests."""
    global _telephony
    _telephony = t
