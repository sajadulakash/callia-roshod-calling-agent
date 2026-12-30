"""Calling engine and eligibility against the real test database, with a fake phone system."""

from __future__ import annotations

import pytest
import asyncio
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.config import Settings, get_settings
from app.models import Call, Callback, StaffUser
from app.roshod.base import Credit
from app.services import app_settings, callbacks, permissions, pitch
from app.services.calls import apply_status, queue_call, request_hangup
from app.services.eligibility import check_eligibility, gather_facts
from app.voice.telephony import StartUnknown
from app.timeutil import now_utc
from tests.conftest import NOW
from worker.dispatcher import Engine
from worker.monitor import monitor_live


def engine(sm, roshod, phone, **overrides) -> Engine:
    settings = get_settings().model_copy(update=overrides) if overrides else get_settings()
    return Engine(sm, roshod, phone, settings)


async def statuses(sm) -> dict[str, str]:
    async with sm() as s:
        rows = await s.execute(select(Call.employee_id, Call.status, Call.status_reason).order_by(Call.queued_at))
        return {e: (st if not r else f"{st}:{r}") for e, st, r in rows}


async def queue(sm, roshod, employee_id, source="call_now"):
    async with sm() as s:
        settings = await app_settings.load(s)
        call, verdict = await queue_call(s, roshod, settings, employee_id, source, NOW)
        await s.commit()
        return call, verdict


# ---------- sample data gives the expected pitch (section 17) ----------
async def test_sample_pitches(seeded, roshod):
    async with seeded() as s:
        results = {}
        for eid in ("E1", "E2", "E3", "E4"):
            e = await roshod.get_employee(eid)
            results[eid] = await pitch.build_context(s, roshod, eid, e.branch_id, NOW)
    assert results["E1"]["pitch"] == "NEVER_SPENT"
    assert results["E2"]["pitch"] == "CAMPAIGN_GAP" and results["E2"]["campaign"]["gap"] == 300
    assert "200" in results["E2"]["campaign"]["progress_bn"] and "300" in results["E2"]["campaign"]["progress_bn"]
    assert results["E3"]["pitch"] == "CREDIT_REMINDER" and results["E3"]["campaign"] is None
    assert results["E4"]["pitch"] == "CREDIT_REMINDER"


# ---------- test 1 and the auto rules ----------
async def test_1_zero_credit_never_dialled(seeded, roshod, phone):
    eng = engine(seeded, roshod, phone)
    async with seeded() as s:
        await app_settings.update(s, {"max_simultaneous_calls": 10}, "test")
        await s.commit()
    assert await eng.fill_queue(NOW, batch=10) >= 1
    await eng.dispatch(NOW)
    dialled = set(phone.dialled)
    numbers = {eid: (await roshod.get_employee(eid)).phone for eid in ("E1", "E2", "E4", "E5", "E6", "E7")}
    assert numbers["E5"] not in dialled  # zero credit
    assert numbers["E6"] not in dialled  # do-not-call
    assert numbers["E7"] not in dialled  # 85% spent: skipped by auto
    assert {numbers["E1"], numbers["E2"], numbers["E4"]} <= dialled
    call, verdict = await queue(seeded, roshod, "E5")
    assert call is None and verdict.reason == "NO_CREDIT"


async def test_bad_number_is_never_callable(seeded, roshod):
    call, verdict = await queue(seeded, roshod, "E8")
    assert call is None and verdict.reason == "BAD_NUMBER"


async def test_call_now_on_85_percent_spent_is_only_a_warning(seeded, roshod):
    call, verdict = await queue(seeded, roshod, "E7")
    assert call is not None and [w["code"] for w in verdict.warnings] == ["CREDIT_RULE"]


# ---------- test 9: do-not-call blocks everything ----------
async def test_9_do_not_call_blocks_call_now_and_cancels_pending(seeded, roshod):
    call, _ = await queue(seeded, roshod, "E1", source="auto")
    assert call is not None
    async with seeded() as s:
        cb = Callback(employee_id="E1", branch_id="HAMIM", due_at=NOW + timedelta(hours=1), status="scheduled")
        s.add(cb)
        await s.commit()
        await permissions.set_do_not_call(s, "E1", "asked", "test")
        await s.commit()
        assert (await s.get(Call, call.id)).status == "cancelled"
        assert (await s.get(Callback, cb.id)).status == "cancelled"
    call, verdict = await queue(seeded, roshod, "E1")
    assert call is None and verdict.reason == "DO_NOT_CALL"
    call, verdict = await queue(seeded, roshod, "E6")  # sample DNC
    assert call is None and verdict.reason == "DO_NOT_CALL"


# ---------- test 7: a fourth call waits ----------
async def test_7_fourth_call_waits_while_three_are_live(seeded, roshod, phone):
    for eid in ("E1", "E2", "E3", "E4"):
        call, verdict = await queue(seeded, roshod, eid)
        assert call is not None, verdict
    eng = engine(seeded, roshod, phone)
    assert await eng.dispatch(NOW) == 3
    st = await statuses(seeded)
    assert sorted(st.values()) == ["queued", "ringing", "ringing", "ringing"]
    # One call ends -> the waiting one starts.
    phone.status["CA0001"] = "completed"
    await monitor_live(seeded, phone, NOW)
    assert await eng.dispatch(NOW) == 1
    assert list((await statuses(seeded)).values()).count("ringing") == 3


async def test_call_now_goes_to_the_front_of_the_queue(seeded, roshod, phone):
    await queue(seeded, roshod, "E1", source="auto")
    await queue(seeded, roshod, "E2", source="call_now")
    async with seeded() as s:
        await app_settings.update(s, {"max_simultaneous_calls": 1}, "test")
        await s.commit()
    await engine(seeded, roshod, phone).dispatch(NOW)
    assert phone.dialled == [(await roshod.get_employee("E2")).phone]


# ---------- test 13: credit reaching zero while queued ----------
async def test_13_credit_reaching_zero_while_queued_cancels_before_dialling(seeded, roshod, phone, monkeypatch):
    await queue(seeded, roshod, "E2")
    original = roshod.get_credit

    async def empty(employee_id):
        return Credit(Decimal(0)) if employee_id == "E2" else await original(employee_id)

    monkeypatch.setattr(roshod, "get_credit", empty)
    await engine(seeded, roshod, phone).dispatch(NOW)
    assert phone.dialled == []
    assert (await statuses(seeded))["E2"] == "cancelled:NO_CREDIT"


# ---------- test 14: two staff press Call now together ----------
async def test_14_two_call_now_presses_create_one_call(seeded, roshod):
    results = await asyncio.gather(*(queue(seeded, roshod, "E2") for _ in range(5)))
    created = [c for c, _ in results if c is not None]
    assert len(created) == 1
    assert {v.reason for c, v in results if c is None} == {"ALREADY_ACTIVE"}
    async with seeded() as s:
        assert await s.scalar(select(func.count()).select_from(Call)) == 1


# ---------- test 15: worker restart never dials twice ----------
async def test_15_restart_during_start_does_not_dial_twice(seeded, roshod, phone):
    await queue(seeded, roshod, "E1")
    phone.fail_with = StartUnknown("timeout")  # the start request times out: phone may be ringing
    eng = engine(seeded, roshod, phone)
    await eng.dispatch(NOW)
    assert (await statuses(seeded))["E1"] == "failed:START_UNKNOWN"
    phone.fail_with = None
    await eng.fill_queue(NOW)  # E1 is not re-dialled automatically... (other employees may be)
    await eng.dispatch(NOW)
    e1 = (await roshod.get_employee("E1")).phone
    assert e1 not in phone.dialled

    # A crash between "ringing" and getting the call_sid:
    await queue(seeded, roshod, "E7")  # not auto-eligible, so not dialled above; call now is allowed
    async with seeded() as s:
        call = await s.scalar(select(Call).where(Call.employee_id == "E7", Call.status == "queued"))
        call.status = "ringing"
        await s.commit()
    assert await eng.recover() == 1
    assert (await statuses(seeded))["E7"] == "failed:START_UNKNOWN"


# ---------- gates ----------
async def test_nothing_dials_when_paused_outside_hours_or_disabled(seeded, roshod, phone):
    await queue(seeded, roshod, "E1")
    assert await engine(seeded, roshod, phone, calls_enabled=False).dispatch(NOW) == 0
    assert await engine(seeded, roshod, phone).fill_queue(NOW.replace(hour=22), batch=10) == 0  # auto: hours apply
    async with seeded() as s:
        await app_settings.update(s, {"master_switch": False}, "test")
        await s.commit()
    assert await engine(seeded, roshod, phone).dispatch(NOW) == 0
    assert phone.dialled == []


async def test_roshod_down_means_no_new_calls(seeded, roshod, phone):
    await queue(seeded, roshod, "E1")
    roshod.offline = True
    assert await engine(seeded, roshod, phone).dispatch(NOW) == 0
    roshod.offline = False
    assert (await statuses(seeded))["E1"] == "queued"


async def test_test_mode_only_dials_the_allowlist(seeded, roshod, phone):
    await queue(seeded, roshod, "E1")
    await queue(seeded, roshod, "E2")
    e2 = (await roshod.get_employee("E2")).phone
    eng = engine(seeded, roshod, phone, telephony="elevenlabs", test_number_allowlist=e2)
    await eng.dispatch(NOW)
    assert phone.dialled == [e2]
    assert (await statuses(seeded))["E1"] == "cancelled:NOT_ALLOWED_NUMBER"


async def test_only_name_honorific_branch_and_token_are_sent_at_dial_time(seeded, roshod, phone):
    await queue(seeded, roshod, "E2")
    await engine(seeded, roshod, phone).dispatch(NOW)
    sent = phone.variables[0]
    assert set(sent) == {"employee_name", "short_name", "honorific", "branch_name", "local_time", "secret__call_token"}
    assert sent["employee_name"] == "করিম" and sent["branch_name"] == "হামিম শাখা"


# ---------- statuses, hang up, callbacks ----------
async def test_status_mapping_and_unanswered_summary(seeded, roshod, phone):
    for eid in ("E1", "E2", "E4"):
        await queue(seeded, roshod, eid)
    await engine(seeded, roshod, phone).dispatch(NOW)
    phone.status.update({"CA0001": "no-answer", "CA0002": "busy", "CA0003": "in-progress"})
    await monitor_live(seeded, phone, NOW)
    st = await statuses(seeded)
    assert (st["E1"], st["E2"], st["E4"]) == ("no_answer", "declined", "in_progress")
    async with seeded() as s:
        no_answer = await s.scalar(select(Call).where(Call.employee_id == "E1"))
        assert no_answer.summary_bn and no_answer.duration_secs == 0  # test 12 for unanswered calls


async def test_8_hang_up_ends_a_live_call(seeded, roshod, phone):
    await queue(seeded, roshod, "E2")
    await engine(seeded, roshod, phone).dispatch(NOW)
    phone.status["CA0001"] = "in-progress"
    await monitor_live(seeded, phone, NOW)
    async with seeded() as s:
        staff = StaffUser(email="s@x.test", full_name="Staff", password_hash="x", role="staff")
        s.add(staff)
        await s.flush()
        call = await s.scalar(select(Call).where(Call.employee_id == "E2"))
        await request_hangup(s, call, staff_id=staff.id)
        await s.commit()
    await monitor_live(seeded, phone, NOW)  # the worker repeats the hang up and reads the status
    assert "CA0001" in phone.hung_up
    async with seeded() as s:
        call = await s.scalar(select(Call).where(Call.employee_id == "E2"))
        assert call.status == "ended_by_staff" and call.ended_at is not None


async def test_hangup_status_is_ended_by_staff():
    call = Call(status="in_progress", hangup_by=1, employee_id="E", branch_id="B", source="auto", priority=2)
    assert await apply_status(_NoSession(), call, "completed", "x", 30) and call.status == "ended_by_staff"


class _NoSession:
    async def get(self, *a, **k):
        return None

    async def execute(self, *a, **k):
        return None


async def test_due_callback_is_dialled_first(seeded, roshod, phone):
    await queue(seeded, roshod, "E1", source="auto")
    async with seeded() as s:
        call = Call(employee_id="E2", employee_name="করিম", branch_id="HAMIM", source="call_now", priority=0,
                    status="completed", queued_at=NOW - timedelta(minutes=5), answered_at=NOW - timedelta(minutes=4))
        s.add(call)
        await s.flush()
        due, _ = callbacks.compute_due(NOW - timedelta(minutes=3), await app_settings.load(s), minutes_from_now=2)
        await callbacks.schedule(s, call, due, "দুই মিনিট পরে")
        await app_settings.update(s, {"max_simultaneous_calls": 1}, "test")
        await s.commit()
    eng = engine(seeded, roshod, phone)
    assert await eng.promote_callbacks(NOW) == 1
    await eng.dispatch(NOW)
    assert phone.dialled == [(await roshod.get_employee("E2")).phone]
    async with seeded() as s:
        dialled = await s.scalar(select(Call).where(Call.employee_id == "E2", Call.source == "callback"))
        assert dialled.status == "ringing" and dialled.callback_id is not None


async def test_callback_waits_while_paused(seeded, roshod, phone):
    async with seeded() as s:
        s.add(Callback(employee_id="E2", branch_id="HAMIM", due_at=NOW - timedelta(minutes=1), status="scheduled"))
        await app_settings.update(s, {"master_switch": False}, "test")
        await s.commit()
    assert await engine(seeded, roshod, phone).promote_callbacks(NOW) == 0
    async with seeded() as s:
        assert (await s.scalar(select(Callback))).status == "scheduled"


async def test_retry_limit_and_one_attempt_per_day(seeded, roshod):
    async with seeded() as s:
        settings = await app_settings.load(s)
        for days_ago in (3, 2, 1):
            s.add(Call(employee_id="E1", branch_id="HAMIM", source="auto", priority=2, status="no_answer",
                       queued_at=NOW - timedelta(days=days_ago), dialled_at=NOW - timedelta(days=days_ago)))
        await s.commit()
        facts = await gather_facts(s, roshod, "E1", NOW)
        assert check_eligibility(facts, "auto", NOW, settings).reason == "RETRY_LIMIT"
        assert check_eligibility(facts, "call_now", NOW, settings).ok
        s.add(Call(employee_id="E2", branch_id="HAMIM", source="auto", priority=2, status="no_answer",
                   queued_at=NOW - timedelta(hours=1), dialled_at=NOW - timedelta(hours=1)))
        await s.commit()
        facts = await gather_facts(s, roshod, "E2", NOW)
        assert check_eligibility(facts, "auto", NOW, settings).reason == "CALLED_RECENTLY"


async def test_seven_day_gap_after_an_answered_call(seeded, roshod):
    async with seeded() as s:
        settings = await app_settings.load(s)
        s.add(Call(employee_id="E1", branch_id="HAMIM", source="auto", priority=2, status="completed",
                   queued_at=NOW - timedelta(days=3), answered_at=NOW - timedelta(days=3)))
        await s.commit()
        facts = await gather_facts(s, roshod, "E1", NOW)
        assert check_eligibility(facts, "auto", NOW, settings).reason == "CALLED_RECENTLY"
        assert check_eligibility(facts, "call_now", NOW, settings).warnings[0]["code"] == "CALLED_RECENTLY"
        assert check_eligibility(facts, "auto", NOW + timedelta(days=5), settings).ok


async def test_activity_log_is_add_only(seeded):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    async with seeded() as s:
        with pytest.raises(DBAPIError):
            await s.execute(text("DELETE FROM activity_log"))
            await s.commit()


# ---------- per-branch settings and the budget stop ----------
async def test_paused_branch_is_not_dialled_but_others_are(seeded, roshod, phone):
    async with seeded() as s:
        await app_settings.update(s, {"branch_overrides": {"HAMIM": {"calling_paused": True}}}, "test")
        await s.commit()
    call, verdict = await queue(seeded, roshod, "E2")  # Hamim
    assert call is None and verdict.reason == "MASTER_OFF"
    call, _ = await queue(seeded, roshod, "E4")  # Rupshi
    assert call is not None
    await engine(seeded, roshod, phone).dispatch(NOW)
    assert phone.dialled == [(await roshod.get_employee("E4")).phone]


async def test_branch_has_its_own_calling_hours(seeded, roshod, phone):
    async with seeded() as s:
        await app_settings.update(
            s, {"branch_overrides": {"RUPSHI": {"calling_hours": {"start": "15:00", "end": "20:00"}}}}, "test")
        await s.commit()
    async with seeded() as s:
        st = (await app_settings.load(s)).for_branch("RUPSHI")
        facts = await gather_facts(s, roshod, "E4", NOW)
        assert check_eligibility(facts, "auto", NOW, st).reason == "OUTSIDE_HOURS"  # 11:00, Rupshi opens 15:00
        facts = await gather_facts(s, roshod, "E2", NOW)
        assert check_eligibility(facts, "auto", NOW, (await app_settings.load(s)).for_branch("HAMIM")).ok
        assert st.calling_hours == {"start": "15:00", "end": "20:00"} and st.min_days_between_calls == 7


async def test_branch_callback_waits_for_its_own_hours(seeded, roshod, phone):
    async with seeded() as s:
        await app_settings.update(
            s, {"branch_overrides": {"HAMIM": {"calling_hours": {"start": "15:00", "end": "20:00"}}}}, "test")
        s.add(Callback(employee_id="E2", branch_id="HAMIM", due_at=NOW - timedelta(minutes=1), status="scheduled"))
        await s.commit()
    eng = engine(seeded, roshod, phone)
    assert await eng.promote_callbacks(NOW) == 0
    assert await eng.promote_callbacks(NOW.replace(hour=15, minute=5)) == 1


async def test_branch_override_validation():
    import pytest

    from app.services.app_settings import validate

    with pytest.raises(ValueError):
        validate("branch_overrides", {"HAMIM": {"max_call_seconds": 100}})  # not a branch setting
    with pytest.raises(ValueError):
        validate("branch_overrides", {"HAMIM": {"calling_hours": {"start": "20:00", "end": "09:00"}}})
    assert validate("branch_overrides", {"HAMIM": {"calling_paused": None}, "RUPSHI": {}}) == {}


async def test_no_new_calls_once_the_monthly_budget_is_used(seeded, roshod, phone):
    await queue(seeded, roshod, "E2")
    async with seeded() as s:
        await app_settings.update(s, {"monthly_credit_budget": 1000}, "test")
        s.add(Call(employee_id="E1", branch_id="HAMIM", source="auto", priority=2, status="completed",
                   queued_at=now_utc(), credits_used=1000, duration_secs=100))
        await s.commit()
    assert await engine(seeded, roshod, phone).dispatch(NOW) == 0
    async with seeded() as s:
        await app_settings.update(s, {"stop_at_budget": False}, "test")
        await s.commit()
    assert await engine(seeded, roshod, phone).dispatch(NOW) == 1


async def test_auto_calling_off_queues_nobody_but_call_now_works(seeded, roshod, phone):
    eng = engine(seeded, roshod, phone)
    async with seeded() as s:
        await app_settings.update(s, {"auto_calling": False}, "test")
        await s.commit()
    assert await eng.fill_queue(NOW, batch=10) == 0
    call, _ = await queue(seeded, roshod, "E1")
    assert call is not None
    await eng.dispatch(NOW)
    assert phone.dialled == [(await roshod.get_employee("E1")).phone]


async def test_real_data_outside_production_only_picks_test_numbers(seeded, roshod, phone):
    e2 = (await roshod.get_employee("E2")).phone
    eng = engine(seeded, roshod, phone, roshod_source="upload", app_env="development", test_number_allowlist=e2)
    async with seeded() as s:
        await app_settings.update(s, {"max_simultaneous_calls": 10}, "test")
        await s.commit()
    assert await eng.fill_queue(NOW, batch=10) == 1
    await eng.dispatch(NOW)
    assert phone.dialled == [e2]


async def test_call_now_ignores_calling_hours_and_breaks(seeded, roshod, phone):
    late = NOW.replace(hour=23, minute=30)
    async with seeded() as s:
        settings = await app_settings.load(s)
        call, verdict = await queue_call(s, roshod, settings, "E1", "call_now", late)
        await s.commit()
    assert call is not None, verdict
    await engine(seeded, roshod, phone).dispatch(late)
    assert phone.dialled == [(await roshod.get_employee("E1")).phone]


async def test_without_twilio_the_call_closes_from_the_elevenlabs_conversation(seeded, roshod, phone):
    await queue(seeded, roshod, "E2")
    await engine(seeded, roshod, phone).dispatch(NOW)
    phone.status.clear()  # no Twilio details: no status at all
    assert await monitor_live(seeded, phone, NOW) == 0
    async with seeded() as s:
        call = await s.scalar(select(Call).where(Call.employee_id == "E2"))
        assert call.status == "ringing"
        conv = call.conversation_id
    phone.conversations = {conv: {
        "conversation_id": conv, "status": "done",
        "metadata": {"start_time_unix_secs": int(NOW.timestamp()) + 10, "call_duration_secs": 186, "cost": 2115},
        "transcript": [{"role": "agent", "message": "আসসালামু আলাইকুম"}, {"role": "user", "message": "জি বলেন"}],
        "analysis": {"data_collection_results": {"outcome": {"value": "interested"}, "summary_bn": {"value": "সারাংশ"}}},
    }}
    assert await monitor_live(seeded, phone, NOW + timedelta(minutes=4)) == 1
    async with seeded() as s:
        call = await s.scalar(select(Call).where(Call.employee_id == "E2"))
        assert (call.status, call.outcome, call.duration_secs, call.summary_bn) == ("completed", "interested", 186, "সারাংশ")
        assert call.ended_at == NOW + timedelta(seconds=196)


async def test_without_twilio_an_unanswered_call_is_no_answer(seeded, roshod, phone):
    await queue(seeded, roshod, "E2")
    await engine(seeded, roshod, phone).dispatch(NOW)
    phone.status.clear()
    async with seeded() as s:
        conv = (await s.scalar(select(Call).where(Call.employee_id == "E2"))).conversation_id
    phone.conversations = {conv: {"conversation_id": conv, "status": "failed", "metadata": {}, "transcript": []}}
    assert await monitor_live(seeded, phone, NOW + timedelta(minutes=1)) == 1
    assert (await statuses(seeded))["E2"].startswith("no_answer")


async def test_without_twilio_a_declined_call_closes_from_the_phone_result(seeded, roshod, phone):
    await queue(seeded, roshod, "E2")
    await engine(seeded, roshod, phone).dispatch(NOW)
    phone.status.clear()
    async with seeded() as s:
        conv = (await s.scalar(select(Call).where(Call.employee_id == "E2"))).conversation_id
    # What ElevenLabs really returned for a declined call: still "initiated", result in metadata.
    phone.conversations = {conv: {"conversation_id": conv, "status": "initiated", "transcript": [],
                                  "metadata": {"phone_call": {"call_result": "no_answer"}}}}
    assert await monitor_live(seeded, phone, NOW + timedelta(seconds=30)) == 1
    assert (await statuses(seeded))["E2"].startswith("no_answer")


async def test_without_twilio_a_call_that_never_connects_closes_after_two_minutes(seeded, roshod, phone):
    await queue(seeded, roshod, "E2")
    await engine(seeded, roshod, phone).dispatch(NOW)
    phone.status.clear()
    async with seeded() as s:
        conv = (await s.scalar(select(Call).where(Call.employee_id == "E2"))).conversation_id
    phone.conversations = {conv: {"conversation_id": conv, "status": "initiated", "transcript": [], "metadata": {}}}
    assert await monitor_live(seeded, phone, NOW + timedelta(seconds=60)) == 0
    assert await monitor_live(seeded, phone, NOW + timedelta(seconds=150)) == 1
    assert (await statuses(seeded))["E2"].startswith("no_answer")


@pytest.mark.parametrize("outcome", ["busy", "rude_ended", "off_topic_ended"])
async def test_difficult_call_outcomes_are_saved(seeded, roshod, phone, outcome):
    await queue(seeded, roshod, "E2")
    await engine(seeded, roshod, phone).dispatch(NOW)
    phone.status.clear()
    async with seeded() as s:
        conv = (await s.scalar(select(Call).where(Call.employee_id == "E2"))).conversation_id
    phone.conversations = {conv: {
        "conversation_id": conv, "status": "done",
        "metadata": {"start_time_unix_secs": int(NOW.timestamp()) + 5, "call_duration_secs": 40},
        "transcript": [{"role": "user", "message": "x"}],
        "analysis": {"data_collection_results": {"outcome": {"value": outcome}}},
    }}
    assert await monitor_live(seeded, phone, NOW + timedelta(minutes=2)) == 1
    async with seeded() as s:
        call = await s.scalar(select(Call).where(Call.employee_id == "E2"))
        assert (call.status, call.outcome) == ("completed", outcome)


def test_prompt_covers_difficult_calls():
    from app.voice import prompt
    for word in ("ANGRY or RUDE", "JOKING or NONSENSE", "BUSY", "SILENCE", "CLEAR REFUSAL",
                 "DO NOT CALL AGAIN", "WRONG PERSON", "ROBOT?"):
        assert word in prompt.SYSTEM_PROMPT
    for o in ("busy", "rude_ended", "off_topic_ended"):
        assert o in prompt.DATA_COLLECTION["outcome"]["description"]


def test_prompt_asks_only_never_buyers_about_roshod():
    from app.services import campaigns as camp
    from app.services.pitch import GUIDE
    from app.voice import prompt
    intro = prompt.SYSTEM_PROMPT.split("# ROSHOD INTRO")[1].split("# WHY COME")[0]
    assert "আপনি কি রশদ সম্পর্কে জানেন?" in intro
    assert "Everyone else (regular, infrequent, or type unknown): do NOT ask" in intro
    assert "ROSHOD INTRO" in GUIDE[camp.NEVER_SPENT]


def test_prompt_treats_outside_price_as_mrp():
    from app.voice import prompt
    assert "OUTSIDE PRICE" in prompt.SYSTEM_PROMPT and "বাইরের দাম" in prompt.SYSTEM_PROMPT
    assert "Never say\n   you do not know what they mean" in prompt.SYSTEM_PROMPT


def test_no_automatic_filler_and_check_line_only_before_lookups():
    from app.voice import prompt
    from app.voice.agent_config import conversation_config
    cfg = conversation_config("https://example.test", "secret-id", 300)
    soft = cfg["turn"]["soft_timeout_config"]
    assert soft["use_llm_generated_message"] is True and soft["timeout_seconds"] == 2.5
    assert "Never 'জি'" in soft["llm_generated_message_prompt_override"]
    assert "একটু দেখে নিচ্ছি।" in prompt.SYSTEM_PROMPT
    assert "Never say a check line before end_call" in prompt.SYSTEM_PROMPT
    assert "DIRECT ANSWERS" in prompt.SYSTEM_PROMPT and "total_price" in prompt.SYSTEM_PROMPT


def test_model_switch_and_eager_turns():
    from app.voice.agent_config import conversation_config
    cfg = conversation_config("https://example.test", "secret-id", 300, llm="claude-haiku-5-5")
    assert cfg["agent"]["prompt"]["llm"] == "claude-haiku-5-5"
    assert cfg["turn"]["turn_eagerness"] == "normal"
    assert conversation_config("https://example.test", "s")["agent"]["prompt"]["llm"] == "claude-opus-5-5"
    with pytest.raises(ValueError):
        conversation_config("https://example.test", "s", llm="gpt-4")


async def test_queued_calls_start_loading_their_shop_prices(seeded, roshod, monkeypatch):
    from app.api import live
    await queue(seeded, roshod, "E2")
    asked = []
    monkeypatch.setattr(roshod, "prefetch", lambda branch_id: asked.append(branch_id))
    monkeypatch.setattr(live, "get_source", lambda: roshod)
    await live.prefetch_live_branches()
    assert asked == [(await roshod.get_employee("E2")).branch_id]


def test_prompt_mentions_campaigns_on_every_call_and_never_sounds_pushy():
    from app.voice import prompt
    p = prompt.SYSTEM_PROMPT
    assert "# CAMPAIGNS" in p and "running_campaigns" in p
    talk = p.split("# WHEN THEY TALK OVER YOU")[1].split("#")[0]
    assert "never say \"একটু শুনুন\"" in talk and "hold_the_floor" not in p


def test_prompt_never_prices_items_above_mrp():
    from app.voice import prompt
    rule = prompt.SYSTEM_PROMPT.split("- PRICE_CHECK")[1].split("OUTSIDE PRICE")[0]
    assert "never bring it up yourself" in rule and "not even the MRP" in rule and "never" in rule
    assert "দাম এখন নিশ্চিত বলতে পারছি না" in rule


async def test_cost_is_blank_until_rates_are_set(seeded):
    from app.services import app_settings, usage
    async with seeded() as s:
        settings = await app_settings.load(s)
        settings.twilio_usd_per_minute = 0
        st = await usage.summary(s, settings)
        assert st["cost_per_minute_bdt"] is None and st["cost_two_minute_call_bdt"] is None
        settings.twilio_usd_per_minute, settings.usd_to_bdt = 0.06, 120
        assert (await usage.summary(s, settings))["cost_per_minute_bdt"] > 0


def test_campaign_comes_first_then_everyday_items_and_short_calls():
    from app.voice import prompt
    text = prompt.SYSTEM_PROMPT
    assert "আপনার জন্য একটা সুখবর আছে" in text and "CAMPAIGN FIRST" in text and "SAY IT ONCE" in text
    assert text.index("CAMPAIGN FIRST") < text.index("EVERYDAY ITEMS") < text.index("KEEP IT LIGHT")
    assert "আপনি সাধারণত কী কী কেনেন" not in text
