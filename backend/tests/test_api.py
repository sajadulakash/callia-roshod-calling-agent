"""HTTP tests: logins and CSRF, dashboard actions, agent tools (identity enforced by the server),
and the post-call webhook (signature, repeats).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import httpx
import pytest
from sqlalchemy import select

from app.main import app
from app.models import Call, Callback, CallPermission, StaffUser
from app.roshod import set_source
from app.roshod.sample import SampleRoshodSource
from app.services import app_settings
from app.services.calls import hash_token
from app.timeutil import now_utc

TOOL = {"X-Tool-Secret": "test-tool-secret-0123456789abcdef"}
PASSWORD = "correct horse battery"


@pytest.fixture
async def api(sm, phone):
    """Real-today sample data, settings that allow calls all day, and the .env admin login."""
    from app.config import get_settings
    from app.security import login_limiter
    from scripts.seed_sample import seed

    login_limiter.failures.clear()
    set_source(SampleRoshodSource())
    async with sm() as s:
        await seed(s)
        await app_settings.update(s, {"master_switch": True, "auto_calling": True, "calling_hours": {"start": "00:00", "end": "23:59"},
                                      "blocked_periods": []}, "test")
        await s.commit()
    st = get_settings()
    old = (st.admin_email, st.admin_password)
    st.admin_email, st.admin_password = "Admin@X.test", PASSWORD
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    st.admin_email, st.admin_password = old
    set_source(None)


async def login(client, email="admin@x.test"):
    r = await client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    client.headers["X-CSRF-Token"] = client.cookies.get("callia_csrf")
    return r.json()


async def live_call(sm, employee_id="E2", branch="HAMIM", token="tok-123") -> Call:
    async with sm() as s:
        call = Call(employee_id=employee_id, employee_name="x", branch_id=branch, source="call_now", priority=0,
                    status="in_progress", token_hash=hash_token(token), conversation_id=f"conv-{employee_id}",
                    call_sid=f"CA-{employee_id}", dialled_at=now_utc(), answered_at=now_utc())
        s.add(call)
        await s.commit()
        return call


# ---------- logins ----------
async def test_login_required_and_csrf(api):
    assert (await api.get("/api/employees")).status_code == 401
    r = await api.post("/api/auth/login", json={"email": "admin@x.test", "password": "wrong"})
    assert r.status_code == 401 and r.json()["code"] == "BAD_LOGIN"
    await login(api)
    assert (await api.get("/api/auth/me")).json()["role"] == "admin"
    r = await api.patch("/api/settings", json={"max_simultaneous_calls": 2}, headers={"X-CSRF-Token": "forged"})
    assert r.status_code == 403 and r.json()["code"] == "CSRF"


async def test_login_rate_limit(api):
    for _ in range(5):
        await api.post("/api/auth/login", json={"email": "admin@x.test", "password": "nope"})
    r = await api.post("/api/auth/login", json={"email": "admin@x.test", "password": PASSWORD})
    assert r.status_code == 429


async def test_only_the_env_admin_can_log_in(api, sm):
    async with sm() as s:  # an old account in the database must not work any more
        s.add(StaffUser(email="staff@x.test", full_name="Staff", password_hash="x", role="staff"))
        await s.commit()
    r = await api.post("/api/auth/login", json={"email": "staff@x.test", "password": PASSWORD})
    assert r.status_code == 401
    assert (await api.get("/api/users")).status_code == 404
    assert (await api.get("/api/activity")).status_code == 404


async def test_changing_the_env_password_ends_sessions(api):
    from app.config import get_settings

    await login(api)
    assert (await api.get("/api/auth/me")).status_code == 200
    get_settings().admin_password = "a different password"
    assert (await api.get("/api/auth/me")).status_code == 401


async def test_settings_are_validated(api):
    await login(api)
    r = await api.patch("/api/settings", json={"max_simultaneous_calls": 99})
    assert r.status_code == 400
    r = await api.patch("/api/settings", json={"max_simultaneous_calls": 5})
    assert r.json()["max_simultaneous_calls"] == 5


# ---------- dashboard actions ----------
async def test_call_now_and_its_errors(api, sm):
    await login(api)
    r = await api.post("/api/calls", json={"employee_id": "E2"})
    assert r.status_code == 200 and r.json()["call"]["status"] == "queued"
    again = await api.post("/api/calls", json={"employee_id": "E2"})
    assert again.status_code == 409 and again.json()["code"] == "ALREADY_ACTIVE"
    zero = await api.post("/api/calls", json={"employee_id": "E5"})
    assert zero.json()["code"] == "NO_CREDIT"
    dnc = await api.post("/api/calls", json={"employee_id": "E6"})
    assert dnc.json() == {"code": "DO_NOT_CALL", "message": "This employee asked not to be called."}
    queue = (await api.get("/api/queue")).json()["items"]
    assert [i["employee_id"] for i in queue if i["kind"] == "call"] == ["E2"]
    cancel = await api.post(f"/api/calls/{queue[0]['id']}/cancel")
    assert cancel.json()["status"] == "cancelled"


async def test_employees_list_shows_credit_and_reasons(api):
    await login(api)
    data = (await api.get("/api/employees", params={"branch_id": "HAMIM"})).json()
    by_id = {e["id"]: e for e in data["items"]}
    assert by_id["E5"]["eligibility"]["reason"] == "NO_CREDIT"
    assert by_id["E8"]["eligibility"]["reason"] == "BAD_NUMBER"
    assert by_id["E2"]["credit_left"] == 1800 and by_id["E2"]["phone_masked"].endswith("02")
    assert "+8801700000002" not in json.dumps(data)  # full numbers never leave the server


async def test_dnc_removal_needs_a_reason(api):
    await login(api)
    assert (await api.request("DELETE", "/api/employees/E6/do-not-call")).status_code == 400
    assert (await api.request("DELETE", "/api/employees/E6/do-not-call", json={"reason": "said yes"})).status_code == 200


async def test_campaign_create_preview_and_stop(api):
    await login(api)
    preview = await api.post("/api/campaigns/preview", json={"type": "flat_discount", "basis": "per_purchase",
                                                              "threshold": 3000, "discount_amount": 100,
                                                              "reward_text_bn": "বিলে ছাড়"})
    assert preview.json()["preview_bn"] == "বিলে ছাড়"
    bad = await api.post("/api/campaigns", json={"name": "x", "branch_id": "HAMIM", "type": "flat_discount",
                                                 "basis": "per_purchase", "threshold": 3000, "reward_text_bn": "x",
                                                 "starts_on": "2026-12-01", "ends_on": "2026-12-31"})
    assert bad.status_code == 400 and bad.json()["code"] == "DISCOUNT_REQUIRED"
    ok = await api.post("/api/campaigns", json={"name": "Rupshi lottery", "branch_id": "RUPSHI", "type": "lottery",
                                                "basis": "cumulative", "threshold": 1000, "reward_text_bn": "লটারি",
                                                "starts_on": "2026-01-01", "ends_on": "2030-12-31"})
    assert ok.status_code == 200 and ok.json()["state"] == "active"
    stopped = await api.post(f"/api/campaigns/{ok.json()['id']}/stop")
    assert stopped.json()["state"] == "ended"


async def test_prices_by_branch(api):
    await login(api)
    hamim = (await api.get("/api/prices", params={"branch_id": "HAMIM", "search": "চিপস"})).json()["items"][0]
    rupshi = (await api.get("/api/prices", params={"branch_id": "RUPSHI", "search": "চিপস"})).json()["items"][0]
    assert (hamim["roshod_price"], rupshi["roshod_price"]) == (14, 13)


async def test_hangup_endpoint(api, sm):
    await login(api)
    call = await live_call(sm)
    r = await api.post(f"/api/calls/{call.id}/hangup")
    assert r.status_code == 200 and r.json()["hangup_by_name"] == "Admin"
    assert (await api.post(f"/api/calls/{call.id}/cancel")).status_code == 409


async def test_hangup_without_twilio_details_closes_the_call_on_the_dashboard(api, sm):
    from app.config import get_settings
    from app.voice.telephony import ElevenLabsTelephony, set_telephony

    st = get_settings()
    old = (st.telephony, st.twilio_account_sid, st.twilio_auth_token)
    st.telephony, st.twilio_account_sid, st.twilio_auth_token = "elevenlabs", "", ""
    set_telephony(ElevenLabsTelephony(st))
    try:
        await login(api)
        call = await live_call(sm)
        r = await api.post(f"/api/calls/{call.id}/hangup")
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "ended_by_staff"
    finally:
        st.telephony, st.twilio_account_sid, st.twilio_auth_token = old
        set_telephony(None)


# ---------- agent tools ----------
async def test_tools_need_the_secret_and_a_live_call(api, sm):
    await live_call(sm)
    r = await api.post("/agent-tools/get_credit", headers={"X-Tool-Secret": "wrong", "X-Call-Token": "tok-123"})
    assert r.status_code == 401
    r = await api.post("/agent-tools/get_credit", headers={**TOOL, "X-Call-Token": "unknown"})
    assert r.status_code == 404


async def test_16_and_11_no_credit_details_before_identity(api, sm):
    await live_call(sm)
    h = {**TOOL, "X-Call-Token": "tok-123"}
    assert (await api.post("/agent-tools/get_credit", headers=h)).json()["result"] == "IDENTITY_NOT_CONFIRMED"
    assert (await api.post("/agent-tools/get_campaigns", headers=h)).json()["result"] == "IDENTITY_NOT_CONFIRMED"
    no = (await api.post("/agent-tools/confirm_identity", headers=h, json={"confirmed": False})).json()
    assert no["result"] == "NOT_CONFIRMED" and "credit_left" not in no and "1800" not in json.dumps(no)
    wrong = (await api.post("/agent-tools/mark_wrong_person", headers=h, json={"wrong_number": False})).json()
    assert wrong["result"] == "SAVED"
    assert (await api.post("/agent-tools/get_credit", headers=h)).json()["result"] == "IDENTITY_NOT_CONFIRMED"


async def test_3_confirmed_identity_gets_pitch_and_exact_gap(api, sm):
    await live_call(sm)
    h = {**TOOL, "X-Call-Token": "tok-123"}
    yes = (await api.post("/agent-tools/confirm_identity", headers=h, json={"confirmed": True})).json()
    assert yes["result"] == "CONFIRMED" and yes["pitch"] == "CAMPAIGN_GAP"
    assert yes["credit_left"] == 1800 and yes["campaign"]["gap"] == 300
    assert yes["today_discounts"] and {"name_bn", "roshod_price"} <= set(yes["today_discounts"][0])
    assert {i["item"] for i in yes.get("everyday_items", [])} <= {"চাল", "ডাল", "তেল", "আটা", "ময়দা"}
    assert yes["running_campaigns"] and yes["running_campaigns"][0]["sentence_bn"]
    credit = (await api.post("/agent-tools/get_credit", headers=h)).json()
    assert credit["credit_left"] == 1800
    async with sm() as s:
        call = await s.scalar(select(Call).where(Call.employee_id == "E2"))
        assert call.identity_ok and call.pitch == "CAMPAIGN_GAP"


async def test_lookup_products_uses_the_callers_branch(api, sm):
    await live_call(sm, "E4", "RUPSHI", token="tok-r")
    out = (await api.post("/agent-tools/lookup_products", headers={**TOOL, "X-Call-Token": "tok-r"},
                          json={"items": [{"name": "চিপস", "quantity": 2}, {"name": "চাল"}]})).json()
    chips, rice = out["items"]
    assert chips["roshod_price"] == 13 and chips["saving"] == 4 and rice["result"] == "NOT_SOLD"
    assert out["total_saving"] == 4


async def test_roshod_slow_returns_unavailable(api, sm, monkeypatch):
    import asyncio

    from app.config import get_settings
    from app.roshod import get_source

    await live_call(sm)

    async def slow(*a, **k):
        await asyncio.sleep(2)

    monkeypatch.setattr(get_source(), "catalog", slow)
    monkeypatch.setattr(get_settings(), "price_timeout_seconds", 0.5)
    out = (await api.post("/agent-tools/lookup_products", headers={**TOOL, "X-Call-Token": "tok-123"},
                          json={"items": [{"name": "চিপস"}]})).json()
    assert out["result"] == "UNAVAILABLE"


async def test_schedule_callback_tool(api, sm):
    await live_call(sm)
    out = (await api.post("/agent-tools/schedule_callback", headers={**TOOL, "X-Call-Token": "tok-123"},
                          json={"minutes_from_now": 2, "words_used": "দুই মিনিট পরে"})).json()
    assert out["result"] == "SCHEDULED" and out["time_bn"].startswith("আজ")
    again = (await api.post("/agent-tools/schedule_callback", headers={**TOOL, "X-Call-Token": "tok-123"},
                            json={"minutes_from_now": 30, "words_used": "আধা ঘণ্টা পরে"})).json()
    assert again["result"] == "SCHEDULED"
    async with sm() as s:
        rows = list(await s.scalars(select(Callback).order_by(Callback.id)))
        assert [r.status for r in rows] == ["cancelled", "scheduled"]  # the new one replaces the old
        assert (await s.scalar(select(Call))).outcome == "callback_requested"


async def test_9_do_not_call_from_the_call_blocks_call_now(api, sm):
    await live_call(sm)
    out = (await api.post("/agent-tools/mark_do_not_call", headers={**TOOL, "X-Call-Token": "tok-123"},
                          json={"reason": "আর ফোন দিবেন না"})).json()
    assert out["result"] == "SAVED"
    async with sm() as s:
        assert (await s.get(CallPermission, "E2")).do_not_call
        call = await s.scalar(select(Call))
        call.status = "completed"
        await s.commit()
    await login(api)
    assert (await api.post("/api/calls", json={"employee_id": "E2"})).json()["code"] == "DO_NOT_CALL"


# ---------- post-call webhook ----------
def signed(body: dict) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    ts = int(time.time())
    sig = hmac.new(b"test-webhook-secret", f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {"ElevenLabs-Signature": f"t={ts},v0={sig}", "Content-Type": "application/json"}


EVENT = {
    "type": "post_call_transcription",
    "data": {
        "conversation_id": "conv-E2",
        "transcript": [{"role": "agent", "message": "আসসালামু আলাইকুম", "time_in_call_secs": 0},
                       {"role": "user", "message": "জি", "time_in_call_secs": 3}],
        "metadata": {"call_duration_secs": 95, "cost": 640},
        "analysis": {"data_collection_results": {
            "summary_bn": {"value": "করিম ভাই আগ্রহী, তেল ও চিনি কিনবেন।"},
            "outcome": {"value": "interested"},
            "do_not_call_requested": {"value": False}}},
    },
}


async def test_12_and_17_webhook_saves_once(api, sm):
    await live_call(sm)
    raw, headers = signed(EVENT)
    assert (await api.post("/webhooks/elevenlabs", content=raw, headers=headers)).status_code == 200
    async with sm() as s:
        call = await s.scalar(select(Call))
        first = (call.status, call.summary_bn, call.duration_secs, call.credits_used, call.outcome)
    assert first == ("completed", "করিম ভাই আগ্রহী, তেল ও চিনি কিনবেন।", 95, 640, "interested")

    changed = json.loads(json.dumps(EVENT))
    changed["data"]["analysis"]["data_collection_results"]["summary_bn"]["value"] = "অন্য কিছু"
    raw2, headers2 = signed(changed)
    assert (await api.post("/webhooks/elevenlabs", content=raw2, headers=headers2)).status_code == 200
    async with sm() as s:
        assert (await s.scalar(select(Call))).summary_bn == first[1]  # a repeat changes nothing


async def test_webhook_rejects_bad_signature(api, sm):
    raw, headers = signed(EVENT)
    headers["ElevenLabs-Signature"] = headers["ElevenLabs-Signature"][:-4] + "0000"
    assert (await api.post("/webhooks/elevenlabs", content=raw, headers=headers)).status_code == 401


async def test_webhook_dnc_found_in_transcript_blocks_calls(api, sm):
    await live_call(sm)
    event = json.loads(json.dumps(EVENT))
    event["data"]["analysis"]["data_collection_results"]["do_not_call_requested"] = {"value": True}
    raw, headers = signed(event)
    await api.post("/webhooks/elevenlabs", content=raw, headers=headers)
    async with sm() as s:
        assert (await s.get(CallPermission, "E2")).do_not_call
        assert (await s.scalar(select(Call))).outcome == "do_not_call"


async def test_initiation_failure_webhook(api, sm):
    await live_call(sm)
    raw, headers = signed({"type": "call_initiation_failure",
                           "data": {"conversation_id": "conv-E2", "failure_reason": "busy",
                                    "metadata": {"type": "twilio", "body": {"SipResponseCode": "486"}}}})
    await api.post("/webhooks/elevenlabs", content=raw, headers=headers)
    async with sm() as s:
        call = await s.scalar(select(Call))
        assert call.status == "declined" and "sip:486" in call.raw_status and call.summary_bn


async def test_health(api):
    r = await api.get("/health")
    assert r.json()["database"] is True and r.json()["roshod"] is True


async def test_call_history_exports_filtered_rows_as_excel(api, sm):
    from io import BytesIO
    from openpyxl import load_workbook
    await login(api)
    await live_call(sm, "E2")
    r = await api.get("/api/calls/export")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    ws = load_workbook(BytesIO(r.content)).active
    assert [c.value for c in ws[1]][:3] == ["Date", "Time", "Employee"]
    listed = (await api.get("/api/calls", params={"page_size": 200})).json()["total"]
    assert listed >= 1 and ws.max_row - 1 == listed
    none = await api.get("/api/calls/export", params={"search": "no-such-person-xyz"})
    assert load_workbook(BytesIO(none.content)).active.max_row == 1


async def test_credit_list_template_is_in_the_upload_format(api):
    from app.services import credit_lists
    await login(api)
    r = await api.get("/api/credit-lists/template")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    parsed = credit_lists.parse("credit-list-template.xlsx", r.content)
    assert len(parsed.rows) == 2 and parsed.rows[1].buyer_type == "regular"


async def test_other_campaign_with_free_text_and_optional_spend(api):
    await login(api)
    base = {"branch_id": "HAMIM", "basis": "cumulative", "reward_text_bn": "১টা কিনলে ১টা ফ্রি",
            "starts_on": "2026-01-01", "ends_on": "2030-12-31"}
    open_ = await api.post("/api/campaigns", json={**base, "name": "BOGO", "type": "other"})
    assert open_.status_code == 200, open_.text
    assert open_.json()["type"] == "other" and open_.json()["threshold"] is None
    with_spend = await api.post("/api/campaigns", json={**base, "name": "Gift", "type": "other", "threshold": 500})
    assert with_spend.json()["threshold"] == 500
    lottery = await api.post("/api/campaigns", json={**base, "name": "L", "type": "lottery"})
    assert lottery.status_code == 400 and lottery.json()["code"] == "SPEND_REQUIRED"


# ---------- records ----------
async def answered_call(sm, employee_id="E2") -> Call:
    from datetime import timedelta
    async with sm() as s:
        call = Call(employee_id=employee_id, employee_name="Rahim", branch_id="HAMIM", source="call_now", priority=0,
                    status="completed", conversation_id=f"conv-rec-{employee_id}", call_sid=f"CA-rec-{employee_id}",
                    dialled_at=now_utc(), answered_at=now_utc(), ended_at=now_utc() - timedelta(minutes=1),
                    transcript=[{"role": "agent", "message": "একটু থামুন, আমাকে বলতে দিন।", "time_in_call_secs": 0},
                                {"role": "user", "message": "জি।", "time_in_call_secs": 3}])
        s.add(call)
        await s.commit()
        return call


async def test_recordings_are_saved_in_the_project_folder(sm, tmp_path, monkeypatch):
    from app.models import CallRecording
    from app.services import recordings
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "recordings_dir", str(tmp_path))
    call = await answered_call(sm)

    class Audio:
        def __init__(self, data):
            self.data = data

        async def get_audio(self, conversation_id):
            return self.data

    assert await recordings.fetch_new(sm, Audio(None)) == 0  # not ready yet: try again later
    async with sm() as s:
        assert (await s.get(CallRecording, call.id)).status == "pending"
    assert await recordings.fetch_new(sm, Audio((b"ID3fake", "audio/mpeg"))) == 1
    async with sm() as s:
        rec = await s.get(CallRecording, call.id)
        assert rec.status == "saved" and recordings.file_for(rec).read_bytes() == b"ID3fake"
    assert await recordings.fetch_new(sm, Audio((b"x", "audio/mpeg"))) == 0  # saved once only


async def test_review_a_call_and_export_the_feedback(api, sm):
    from io import BytesIO
    from openpyxl import load_workbook
    await login(api)
    call = await answered_call(sm)
    listed = (await api.get("/api/records", params={"review": "unreviewed"})).json()
    assert listed["total"] == 1 and listed["items"][0]["recording"]["status"] == "pending"
    assert (await api.get(f"/api/records/{call.id}/audio")).status_code == 404

    body = {"rating": "needs_fix", "tags": ["rude"], "notes": "Too pushy",
            "line_flags": [{"line": 0, "note": "রূঢ় শোনায়; বলবে: জি, বলুন।"}]}
    r = await api.put(f"/api/records/{call.id}/review", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["rating"] == "needs_fix" and r.json()["line_flags"][0]["line"] == 0
    bad = await api.put(f"/api/records/{call.id}/review", json={"line_flags": [{"line": 9}]})
    assert bad.status_code == 400 and bad.json()["code"] == "BAD_LINE"
    assert (await api.get("/api/records", params={"review": "needs_fix"})).json()["total"] == 1
    assert (await api.get("/api/records", params={"review": "unreviewed"})).json()["total"] == 0

    x = await api.get("/api/records/export")
    wb = load_workbook(BytesIO(x.content))
    assert wb["Reviews"].max_row == 2 and wb["Reviews"]["F2"].value == "Needs fixing"
    assert wb["Flagged lines"]["E2"].value == "একটু থামুন, আমাকে বলতে দিন।"

    assert (await api.delete(f"/api/records/{call.id}/review")).status_code == 200
    assert (await api.get(f"/api/records/{call.id}")).json()["review"] is None
