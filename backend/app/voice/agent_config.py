"""The NEW Roshod agent's configuration for ElevenLabs (handoff sections 10 and 11).

Turn-taking, voice and LLM settings are carried over from the old shopkeeper Callia.
"""

from __future__ import annotations

from typing import Any

from . import prompt

AGENT_NAME = "Callia - Roshod"
LANGUAGE = "bn"
LLM = "claude-opus-5-5"  # default; AGENT_LLM in .env or setup_agent --llm switches it for a speed test
LLMS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")  # offered by ElevenLabs
VOICE_ID = "cgSgspJ2msm6clMCkdW9"  # Jessica. Planned: Israt bAflOx3qWJ0dSskWpOUH once added to My Voices
TTS_MODEL = "eleven_v4_turbo"
# The voice reads "রোশদ" as a clipped "Rosh-d". Say it as "রশদ" everywhere (also inside রোশদে, রোশদের),
# while transcripts and summaries keep the normal spelling.
PRONUNCIATION_DICT_NAME = "Callia Roshod pronunciation"
PRONUNCIATION_RULES = [
    {"type": "alias", "string_to_replace": "রোশদ", "alias": "রশদ", "word_boundaries": False},
]
SPEECH_SPEED = 0.95
# Shortened from the old "জি ভাই..." because this version also calls women.
# Callia says a short check line itself before a lookup (prompt CHECKING). Only a reply that is
# still silent after FILLER_SECONDS gets a filler, and the model writes it to fit the moment:
# a fixed "জি..." sounded wrong after "call কেটে দেন".
FILLER_SECONDS = 2.5
FILLER_PROMPT = (
    "You are still preparing your answer. Write one very short Bangla phrase, at most four words, "
    "that fits this moment, to fill the silence. If they asked for a price, a total, a discount or "
    "their credit: 'একটু দেখে নিচ্ছি...'. If they asked to end the call, said goodbye or asked not to "
    "be called: 'ঠিক আছে...'. Otherwise 'আচ্ছা...' or 'বুঝেছি...'. Never 'জি'. No numbers, no names, "
    "no questions."
)
SMALL_SOUNDS = ["হ্যাঁ", "হ্যাঁ হ্যাঁ", "হ্যালো", "হ্যালো হ্যালো", "হুম", "হুঁ", "জি", "জি জি", "আচ্ছা", "ও", "ওকে", "ঠিক আছে"]
TOOL_SECRET_NAME = "callia_roshod_tool_secret"

END_CALL_TOOL = {
    "type": "system",
    "name": "end_call",
    "description": (
        "Hangs up the phone. Call it in the SAME reply as your goodbye. Saying goodbye does not hang up by itself."
    ),
    "params": {"system_tool_type": "end_call"},
}



def _obj(properties: dict[str, Any], required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}


def webhook_tool(
    name: str, description: str, path: str, base_url: str, secret_id: str, body: dict | None = None
) -> dict:
    return {
        "type": "webhook",
        "name": name,
        "description": description,
        "response_timeout_secs": 5,
        "pre_tool_speech": "off",
        "api_schema": {
            "url": f"{base_url.rstrip('/')}/agent-tools/{path}",
            "method": "POST",
            "request_headers": {
                "X-Tool-Secret": {"secret_id": secret_id},
                "X-Call-Token": {"variable_name": "secret__call_token"},
            },
            "request_body_schema": body or _obj({}, []),
        },
    }


def server_tools(base_url: str, secret_id: str) -> list[dict]:
    s = {"type": "string"}
    return [
        webhook_tool(
            "confirm_identity",
            "Call right after the person answers whether they are the employee. confirmed=true only if they "
            "clearly said yes. Returns the pitch, credit left, spending, campaign sentence, running_campaigns "
            "(mention on every call), past calls, everyday_items (চাল, ডাল, তেল, আটা, ময়দা prices) and "
            "today_discounts (top three, if ready) when confirmed.",
            "confirm_identity",
            base_url,
            secret_id,
            _obj({"confirmed": {"type": "boolean", "description": "True only if they clearly confirmed."}}, ["confirmed"]),
        ),
        webhook_tool(
            "lookup_products",
            "Today's price at THEIR branch for products the employee named. For FOUND items price_type says "
            "what you may say: DISCOUNT (mrp, roshod_price, saving_each, discount_percent, offer_ends), PRICE "
            "(roshod_price only, no discount), PRICE_RANGE (price_from to price_to, depends on the pack). "
            "total_price: the sum of all FOUND items with a fixed price x quantity; say it when they ask "
            "for the total. total_left_out names items not in that sum (price range or price check). "
            "Other results: NOT_SOLD, OUT_OF_STOCK, PRICE_CHECK (Roshod's price is above MRP: say it is available but the price is not confirmed, ask at the shop; give no number, not even MRP), "
            "AMBIGUOUS (ask which one, naming the choices), UNAVAILABLE. Product names in the shop are English.",
            "lookup_products",
            base_url,
            secret_id,
            _obj(
                {
                    "items": {
                        "type": "array",
                        "description": "Products as the employee said them.",
                        "items": _obj(
                            {
                                "name": {**s, "description": (
                                    "Product as the employee said it, in English if you can: brand, product and "
                                    "size, e.g. 'ACI pure salt 1kg', 'soybean oil 1 litre', 'neem soap'.")},
                                "quantity": {"type": "integer", "description": "How many; 1 if not said."},
                            },
                            ["name"],
                        ),
                    }
                },
                ["items"],
            ),
        ),
        webhook_tool(
            "get_discounts",
            "The biggest discounts at THEIR branch today (in stock only): name, mrp, roshod_price, saving_each, "
            "discount_percent. Use when they ask what is on offer or what is cheaper. Result NONE: no discounts today.",
            "get_discounts",
            base_url,
            secret_id,
        ),
        webhook_tool(
            "get_credit",
            "Current credit balance. Works only after identity is confirmed.",
            "get_credit",
            base_url,
            secret_id,
        ),
        webhook_tool(
            "get_campaigns",
            "Active offers at this branch with the exact sentence to say for each. Only after identity is confirmed.",
            "get_campaigns",
            base_url,
            secret_id,
        ),
        webhook_tool(
            "schedule_callback",
            "Schedules a call back. Give EITHER minutes_from_now OR clock_time with day. Say back the time it "
            "returns: it may have been moved into calling hours.",
            "schedule_callback",
            base_url,
            secret_id,
            _obj(
                {
                    "minutes_from_now": {"type": "integer", "description": "For 'call me in 10 minutes'."},
                    "clock_time": {**s, "description": "24-hour HH:MM, e.g. 17:30 for বিকাল সাড়ে পাঁচটা."},
                    "day": {**s, "description": "today, tomorrow or day_after_tomorrow."},
                    "words_used": {**s, "description": "Exactly what they said about the time, in Bangla."},
                },
                ["words_used"],
            ),
        ),
        webhook_tool(
            "mark_do_not_call",
            "Saves at once that this person must not be called again. Use when they ask not to be called.",
            "mark_do_not_call",
            base_url,
            secret_id,
            _obj({"reason": {**s, "description": "Their words, briefly."}}, ["reason"]),
        ),
        webhook_tool(
            "mark_wrong_person",
            "Saves that the person who answered is not the employee.",
            "mark_wrong_person",
            base_url,
            secret_id,
            _obj(
                {"wrong_number": {"type": "boolean", "description": "True if this phone is not the employee's at all."}},
                ["wrong_number"],
            ),
        ),
    ]


def conversation_config(base_url: str, secret_id: str, max_call_seconds: int = 300, llm: str = LLM,
                        pronunciation: dict | None = None) -> dict:
    """pronunciation: {"pronunciation_dictionary_id", "version_id"} of the PRONUNCIATION_RULES dictionary."""
    if llm not in LLMS:
        raise ValueError(f"Unknown LLM {llm!r}; choose one of {', '.join(LLMS)}")
    tts = {"model_id": TTS_MODEL, "voice_id": VOICE_ID, "speed": SPEECH_SPEED}
    if pronunciation:
        tts["pronunciation_dictionary_locators"] = [pronunciation]
    return {
        "agent": {
            "language": LANGUAGE,
            "first_message": prompt.FIRST_MESSAGE,
            # The greeting always finishes; what they say meanwhile is still heard.
            "disable_first_message_interruptions": True,
            "max_conversation_duration_message": prompt.TIME_LIMIT_MESSAGE,
            "dynamic_variables": {
                "dynamic_variable_placeholders": {
                    "employee_name": "রহিম",
                    "short_name": "রহিম",
                    "honorific": "ভাই",
                    "branch_name": "হামিম শাখা",
                    "local_time": "Tuesday 15:00",
                }
            },
            "prompt": {
                "prompt": prompt.SYSTEM_PROMPT,
                "llm": llm,
                "temperature": 0.3,
                "reasoning_effort": "low",
                # Everything goes in "tools": when tools are sent, ElevenLabs drops "built_in_tools",
                # so end_call must be here or Callia can never hang up.
                "tools": [END_CALL_TOOL, *server_tools(base_url, secret_id)],
            },
        },
        "tts": tts,
        "asr": {"keywords": ["রোশদ", "রশদ", "ক্যালিয়া", "ক্রেডিট"]},
        "turn": {
            "turn_eagerness": "normal",
            "turn_timeout": 4.0,
            "interruption_ignore_terms": SMALL_SOUNDS,
            "transcribe_on_disabled_interruptions": True,
            "soft_timeout_config": {
                "timeout_seconds": FILLER_SECONDS,
                "message": "আচ্ছা...",  # only if the model cannot write one in time
                "use_llm_generated_message": True,
                "llm_generated_message_prompt_override": FILLER_PROMPT,
                "max_soft_timeouts_per_generation": 1,
                "randomize_fillers": False,
                "additional_soft_timeout_messages": [],
            },
        },
        "vad": {"background_voice_detection": True},
        "conversation": {"max_duration_seconds": max_call_seconds},
    }


def platform_settings(post_call_webhook_id: str | None) -> dict:
    settings: dict[str, Any] = {
        "data_collection": prompt.DATA_COLLECTION,
        # No recordings until the recording question is answered.
        "privacy": {"record_voice": True},  # audio for the Records page
        "summary_language": "bn",
    }
    if post_call_webhook_id:
        # Per-agent webhook, so the old shopkeeper agent's calls never arrive here.
        settings["workspace_overrides"] = {
            "webhooks": {
                "post_call_webhook_id": post_call_webhook_id,
                "events": ["transcript", "call_initiation_failure"],
            }
        }
    return settings


def tool_names(config: dict) -> list[str]:
    return [t["name"] for t in config["agent"]["prompt"]["tools"]]
