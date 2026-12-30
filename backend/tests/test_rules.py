"""Pure rules: phone numbers, calling hours, campaigns, product matching, callbacks,
agent configuration and safety checks. No database needed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.config import OLD_AGENT_IDS, Settings
from app.models import Campaign
from app.phone import mask, normalize_bd_mobile
from app.roshod.base import Purchase
from app.roshod.sample import SAMPLE_ALIASES, SampleRoshodSource
from app.services import app_settings, callbacks, campaigns as camp, hours, savings
from app.services.app_settings import AppSettings
from app.timeutil import DHAKA
from app.voice import agent_config, prompt
from app.webhooks.elevenlabs import verify_signature

S = AppSettings()
TUE_11 = datetime(2026, 12, 22, 11, 0, tzinfo=DHAKA)  # Tuesday
FRI_13 = datetime(2026, 12, 25, 13, 0, tzinfo=DHAKA)  # Friday prayer break


# ---------- phone numbers ----------
@pytest.mark.parametrize("raw,expected", [
    ("01712345678", "+8801712345678"),
    ("+880 1712-345678", "+8801712345678"),
    ("০১৭১২৩৪৫৬৭৮", "+8801712345678"),
    ("008801712345678", "+8801712345678"),
    ("01212345678", None),  # not a mobile operator prefix
    ("+14155550100", None),  # not Bangladesh
    ("12345", None),
    (None, None),
])
def test_normalize(raw, expected):
    assert normalize_bd_mobile(raw) == expected


def test_mask_hides_the_middle():
    assert mask("+8801712345678") == "+880171XXXXX78"


# ---------- calling hours ----------
def test_hours_open_and_closed():
    assert hours.is_open(TUE_11, S)
    assert not hours.is_open(TUE_11.replace(hour=8, minute=59), S)
    assert not hours.is_open(TUE_11.replace(hour=21, minute=0), S)
    assert not hours.is_open(FRI_13, S)  # Friday prayer break
    assert hours.is_open(FRI_13.replace(hour=14, minute=30), S)


def test_next_opening():
    assert hours.next_opening(TUE_11.replace(hour=22), S) == datetime(2026, 12, 23, 9, 0, tzinfo=DHAKA)
    assert hours.next_opening(FRI_13, S) == datetime(2026, 12, 25, 14, 30, tzinfo=DHAKA)
    assert hours.next_opening(TUE_11, S) == TUE_11


# ---------- campaigns (section 8) ----------
def _campaign(type_="lottery", basis="cumulative", threshold=500, discount=None):
    return Campaign(id=1, name="c", branch_id="HAMIM", type=type_, basis=basis, threshold=Decimal(threshold),
                    discount_amount=Decimal(discount) if discount else None, reward_text_bn="লটারিতে অংশ নিতে পারবেন",
                    starts_on=date(2026, 12, 1), ends_on=date(2026, 12, 31))


def _buy(amount, day=date(2026, 12, 19)):
    return Purchase("E", day, Decimal(amount))


def test_cumulative_gap():
    assert camp.evaluate(_campaign(), [_buy(200)], Decimal(1800)) == (camp.REACHABLE, Decimal(300))
    assert camp.evaluate(_campaign(), [_buy(200)], Decimal(200)) == (camp.OUT_OF_REACH, Decimal(300))
    assert camp.evaluate(_campaign(), [_buy(300), _buy(250)], Decimal(10)) == (camp.QUALIFIED, Decimal(0))


def test_purchases_outside_campaign_dates_do_not_count():
    assert camp.evaluate(_campaign(), [_buy(450, date(2026, 11, 30))], Decimal(1000)) == (camp.REACHABLE, Decimal(500))


def test_per_purchase_needs_full_threshold_in_one_basket():
    c = _campaign("flat_discount", "per_purchase", 3000, 100)
    assert camp.evaluate(c, [_buy(2000), _buy(1500)], Decimal(5000)) == (camp.REACHABLE, Decimal(3000))
    lottery = _campaign("lottery", "per_purchase", 500)
    assert camp.evaluate(lottery, [_buy(600)], Decimal(0))[0] == camp.QUALIFIED


def test_18_per_purchase_never_says_spend_x_more():
    text = "একবারে ৩০০০ টাকার কেনাকাটা করলে ১০০ টাকা ছাড়।"
    # The admin's text is said exactly as written, never wrapped or changed.
    assert camp.reward_sentence_bn("flat_discount", "per_purchase", Decimal(3000), Decimal(100), "  " + text) == text
    assert camp.progress_sentence_bn("per_purchase", Decimal(200), Decimal(2800)) is None
    progress = camp.progress_sentence_bn("cumulative", Decimal(200), Decimal(300))
    assert "200" in progress and "আর 300" in progress
    assert camp.progress_sentence_bn("cumulative", Decimal(0), Decimal(500)) is None
    assert "যোগ্য" in camp.progress_sentence_bn("cumulative", Decimal(600), Decimal(0), qualified=True)


def test_pitch_choice():
    reach = camp.CampaignResult(_campaign(), camp.REACHABLE, Decimal(300), Decimal(200))
    out = camp.CampaignResult(_campaign(), camp.OUT_OF_REACH, Decimal(300), Decimal(200))
    assert camp.choose_pitch(False, [reach]) == camp.NEVER_SPENT
    assert camp.choose_pitch(True, [reach]) == camp.CAMPAIGN_GAP
    assert camp.choose_pitch(True, [out]) == camp.CREDIT_REMINDER
    assert camp.choose_pitch(True, []) == camp.CREDIT_REMINDER


# ---------- products and savings (section 11) ----------
async def _prices(branch):
    return (await SampleRoshodSource(today=date(2026, 12, 22)).list_prices(branch, None, 1, 1000)).items


async def test_2_same_product_two_branches_two_prices():
    hamim = savings.lookup([{"name": "চিপস", "quantity": 1}], await _prices("HAMIM"), SAMPLE_ALIASES)
    rupshi = savings.lookup([{"name": "চিপস", "quantity": 1}], await _prices("RUPSHI"), SAMPLE_ALIASES)
    assert hamim["items"][0]["roshod_price"] == 14 and rupshi["items"][0]["roshod_price"] == 13
    assert hamim["items"][0]["mrp"] == rupshi["items"][0]["mrp"] == 15


async def test_4_not_sold_is_a_clear_no():
    out = savings.lookup([{"name": "মাছ"}, {"name": "মিনিকেট চাল"}], await _prices("RUPSHI"), SAMPLE_ALIASES)
    assert [i["result"] for i in out["items"]] == ["NOT_SOLD", "NOT_SOLD"]  # rice is Hamim-only


async def test_ambiguous_size_asks_which_one():
    out = savings.lookup([{"name": "তেল"}], await _prices("HAMIM"), SAMPLE_ALIASES)
    item = out["items"][0]
    assert item["result"] == "AMBIGUOUS" and 2 <= len(item["choices"]) <= 3


async def test_size_and_saving_are_computed_by_the_server():
    out = savings.lookup([{"name": "তেল ১ লিটার", "quantity": 2}, {"name": "chips", "quantity": 3}],
                         await _prices("HAMIM"), SAMPLE_ALIASES)
    oil, chips = out["items"]
    assert oil["result"] == "FOUND" and oil["name_bn"] == "সয়াবিন তেল ১ লিটার" and oil["saving"] == 16
    assert chips["saving"] == 3
    assert out["total_saving"] == 19
    assert out["total_price"] == oil["roshod_price"] * 2 + chips["roshod_price"] * 3
    assert "total_left_out" not in out


async def test_out_of_stock():
    out = savings.lookup([{"name": "লবণ"}], await _prices("HAMIM"), SAMPLE_ALIASES)
    assert out["items"][0]["result"] == "OUT_OF_STOCK" and out["total_saving"] == 0


async def test_weak_match_is_never_a_guess():
    out = savings.lookup([{"name": "ল্যাপটপ"}], await _prices("HAMIM"), SAMPLE_ALIASES)
    assert out["items"][0]["result"] == "NOT_SOLD"


# ---------- callbacks ----------
def test_5_call_me_in_2_minutes():
    due, moved = callbacks.compute_due(TUE_11, S, minutes_from_now=2)
    assert due == TUE_11 + timedelta(minutes=2) and not moved


def test_6_callback_outside_hours_moves_to_next_opening():
    late = TUE_11.replace(hour=20, minute=50)
    due, moved = callbacks.compute_due(late, S, minutes_from_now=30)
    assert moved and due == datetime(2026, 12, 23, 9, 0, tzinfo=DHAKA)
    assert callbacks.time_bn(due, late) == "আগামীকাল সকাল ৯টায়"
    friday, moved = callbacks.compute_due(FRI_13.replace(hour=12), S, clock_time="13:00", day="today")
    assert moved and friday == datetime(2026, 12, 25, 14, 30, tzinfo=DHAKA)


def test_clock_time_in_the_past_means_later():
    due, _ = callbacks.compute_due(TUE_11.replace(hour=16), S, clock_time="05:00", day="today")
    assert due == datetime(2026, 12, 22, 17, 0, tzinfo=DHAKA)  # "৫টা" said at 4 pm = 5 pm
    assert callbacks.time_bn(due, TUE_11) == "আজ বিকাল ৫টায়"


def test_callback_needs_a_time():
    with pytest.raises(callbacks.CallbackError):
        callbacks.compute_due(TUE_11, S)


# ---------- agent configuration (sections 10-12) ----------
def test_19_agent_config_always_includes_end_call():
    config = agent_config.conversation_config("https://example.test", "secret_x")
    names = agent_config.tool_names(config)
    assert names[0] == "end_call" and "hold_the_floor" not in names
    assert {"confirm_identity", "lookup_products", "get_credit", "get_campaigns", "schedule_callback",
            "mark_do_not_call", "mark_wrong_person"} <= set(names)
    assert "built_in_tools" not in config["agent"]["prompt"]
    assert config["agent"]["prompt"]["llm"] == "claude-opus-5-5"
    assert config["agent"]["disable_first_message_interruptions"] is True


def test_agent_config_matches_the_elevenlabs_schema():
    from elevenlabs.types import AgentPlatformSettingsRequestModel, ConversationalConfig

    ConversationalConfig.model_validate(agent_config.conversation_config("https://example.test", "secret_x"))
    AgentPlatformSettingsRequestModel.model_validate(agent_config.platform_settings("hook_1"))


def test_tools_carry_secret_and_call_token_headers():
    for tool in agent_config.conversation_config("https://example.test", "secret_x")["agent"]["prompt"]["tools"]:
        if tool["type"] == "webhook":
            headers = tool["api_schema"]["request_headers"]
            assert headers["X-Tool-Secret"] == {"secret_id": "secret_x"}
            assert headers["X-Call-Token"] == {"variable_name": "secret__call_token"}
            assert tool["api_schema"]["url"].startswith("https://example.test/agent-tools/")


def test_no_credit_or_prices_in_prompt_or_first_message():
    assert "{{credit" not in prompt.SYSTEM_PROMPT and "{{balance" not in prompt.SYSTEM_PROMPT
    assert "{{short_name}}" in prompt.FIRST_MESSAGE and "{{employee_name}}" not in prompt.FIRST_MESSAGE
    # Test 10: the prompt tells Callia to decline orders and invite them to the shop.
    assert "আমি ফোনে অর্ডার নিতে পারি না" in prompt.SYSTEM_PROMPT


def test_calls_are_recorded_for_review_and_per_agent_webhook():
    platform = agent_config.platform_settings("hook_1")
    assert platform["privacy"]["record_voice"] is True
    assert platform["workspace_overrides"]["webhooks"]["post_call_webhook_id"] == "hook_1"


def test_20_old_shopkeeper_agent_is_refused():
    old = next(iter(OLD_AGENT_IDS))
    with pytest.raises(RuntimeError):
        Settings(elevenlabs_agent_id=old).check_safe()
    from app.voice.telephony import ElevenLabsTelephony

    with pytest.raises(RuntimeError):
        ElevenLabsTelephony(Settings(elevenlabs_agent_id=old))
    from scripts.setup_agent import check

    with pytest.raises(SystemExit):
        check(Settings(elevenlabs_agent_id=old, elevenlabs_api_key="k", public_base_url="https://x",
                       agent_tool_secret="x" * 30))


def test_production_refuses_sample_data():
    with pytest.raises(RuntimeError):
        Settings(app_env="production", roshod_source="sample", session_secret="s").check_safe()


# ---------- webhook signature ----------
def _sign(body: bytes, secret: str, ts: int) -> str:
    return f"t={ts},v0=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def test_webhook_signature():
    body = json.dumps({"type": "x"}).encode()
    now = int(time.time())
    assert verify_signature(body, _sign(body, "s", now), "s")
    assert not verify_signature(body + b" ", _sign(body, "s", now), "s")
    assert not verify_signature(body, _sign(body, "other", now), "s")
    assert not verify_signature(body, _sign(body, "s", now - 3600), "s")
    assert not verify_signature(body, "", "s")


def test_calling_days_skip_closed_weekdays():
    from dataclasses import replace

    weekdays_only = replace(S, calling_days=[0, 1, 2, 3])  # Monday to Thursday
    assert hours.is_open(TUE_11, weekdays_only)
    friday_noon = FRI_13.replace(hour=11, minute=0)
    assert not hours.is_open(friday_noon, weekdays_only)
    nxt = hours.next_opening(friday_noon, weekdays_only)
    assert nxt.weekday() == 0 and (nxt.hour, nxt.minute) == (9, 0)  # next Monday 09:00
    assert app_settings.validate("calling_days", [3, 1, 1]) == [1, 3]
    with pytest.raises(ValueError):
        app_settings.validate("calling_days", [])


def test_other_campaign_without_spend_is_open_to_everyone():
    from datetime import date
    from decimal import Decimal
    from app.models import Campaign
    from app.services import campaigns as camp
    c = Campaign(id=9, name="BOGO", branch_id="B", type="other", basis="cumulative", threshold=None,
                 reward_text_bn="১টা কিনলে ১টা ফ্রি", starts_on=date(2026, 1, 1), ends_on=date(2030, 1, 1))
    [r] = camp.evaluate_all([c], [], Decimal(100))
    assert r.result == camp.OPEN and camp.choose_pitch(True, [r]) == camp.CREDIT_REMINDER
    assert camp.progress_sentence_bn(c.basis, r.spent_inside, r.gap) is None


def test_roshod_is_pronounced_roshod_short():
    from app.voice import agent_config
    rule = agent_config.PRONUNCIATION_RULES[0]
    assert (rule["string_to_replace"], rule["alias"], rule["word_boundaries"]) == ("রোশদ", "রশদ", False)
    loc = {"pronunciation_dictionary_id": "pd1", "version_id": "v1"}
    tts = agent_config.conversation_config("https://x", "s", pronunciation=loc)["tts"]
    assert tts["pronunciation_dictionary_locators"] == [loc]
    assert "pronunciation_dictionary_locators" not in agent_config.conversation_config("https://x", "s")["tts"]
