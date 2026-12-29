"""Create or update the NEW Roshod agent on ElevenLabs (handoff section 10).

    python -m scripts.setup_agent            # show what would be sent, change nothing
    python -m scripts.setup_agent --apply    # create/update for real

It refuses to run against the old shopkeeper agent. It needs PUBLIC_BASE_URL (HTTPS) so
ElevenLabs can reach the tools and the post-call webhook. It also:
- stores AGENT_TOOL_SECRET as an ElevenLabs workspace secret (sent as X-Tool-Secret),
- creates a post-call webhook and attaches it to THIS agent only (never workspace-wide),
- writes ELEVENLABS_AGENT_ID and ELEVENLABS_WEBHOOK_SECRET into .env.
"""

from __future__ import annotations

import argparse
import json
import re

from app.config import ENV_FILE, OLD_AGENT_IDS, get_settings
from app.voice import agent_config


def set_env(key: str, value: str) -> None:
    text = ENV_FILE.read_text() if ENV_FILE.exists() else ""
    if re.search(rf"^{key}=", text, re.M):
        text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
    else:
        text += f"\n{key}={value}\n"
    ENV_FILE.write_text(text)
    ENV_FILE.chmod(0o600)


def pronunciation_locator(client) -> dict:
    """Create or update the pronunciation dictionary and return its latest version locator."""
    pd = client.pronunciation_dictionaries
    found = [d for d in (pd.list(page_size=100).pronunciation_dictionaries or [])
             if d.name == agent_config.PRONUNCIATION_DICT_NAME]
    if found:
        res = pd.rules.set(found[0].id, rules=agent_config.PRONUNCIATION_RULES)
    else:
        res = pd.create_from_rules(name=agent_config.PRONUNCIATION_DICT_NAME, rules=agent_config.PRONUNCIATION_RULES)
    return {"pronunciation_dictionary_id": res.id, "version_id": res.version_id}


def check(settings) -> None:
    if settings.elevenlabs_agent_id in OLD_AGENT_IDS:
        raise SystemExit("ELEVENLABS_AGENT_ID is the OLD shopkeeper agent. Clear it; this script makes a new one.")
    if not settings.elevenlabs_api_key:
        raise SystemExit("ELEVENLABS_API_KEY is missing in .env.")
    if not settings.public_base_url.startswith("https://"):
        raise SystemExit("PUBLIC_BASE_URL must be the public HTTPS address of the API (a tunnel in development).")
    if len(settings.agent_tool_secret) < 24:
        raise SystemExit("AGENT_TOOL_SECRET must be a long random string.")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true", help="Really create/update the agent on ElevenLabs.")
    p.add_argument("--llm", choices=agent_config.LLMS, help="Model for this update (default: AGENT_LLM in .env).")
    args = p.parse_args()
    settings = get_settings()
    llm = args.llm or settings.agent_llm

    if not args.apply:
        config = agent_config.conversation_config(settings.public_base_url or "https://PUBLIC_BASE_URL", "SECRET_ID",
                                                  llm=llm)
        print(json.dumps({"tools": agent_config.tool_names(config), "llm": llm,
                          "voice_id": agent_config.VOICE_ID, "first_message": config["agent"]["first_message"]},
                         ensure_ascii=False, indent=2))
        print("\nDry run only. Add --apply to create/update the agent.")
        return

    check(settings)
    from elevenlabs import ElevenLabs
    from elevenlabs.types import AgentPlatformSettingsRequestModel, ConversationalConfig, WebhookHmacSettings

    client = ElevenLabs(api_key=settings.elevenlabs_api_key)

    # 1. Tool secret as a workspace secret (the value never appears in the agent config).
    secrets = client.conversational_ai.secrets.list()
    existing = [s for s in getattr(secrets, "secrets", []) if getattr(s, "name", "") == agent_config.TOOL_SECRET_NAME]
    if existing:
        secret_id = existing[0].secret_id
        client.conversational_ai.secrets.update(secret_id, name=agent_config.TOOL_SECRET_NAME,
                                                value=settings.agent_tool_secret)
    else:
        secret_id = client.conversational_ai.secrets.create(name=agent_config.TOOL_SECRET_NAME,
                                                            value=settings.agent_tool_secret).secret_id

    # 2. Post-call webhook for THIS agent only.
    webhook_url = settings.public_base_url.rstrip("/") + "/webhooks/elevenlabs"
    webhook_id = None
    from elevenlabs.core.api_error import ApiError

    try:
        for hook in getattr(client.webhooks.list(), "webhooks", []) or []:
            if getattr(hook, "webhook_url", None) == webhook_url:
                webhook_id = hook.webhook_id
        if webhook_id is None or not settings.elevenlabs_webhook_secret:
            created = client.webhooks.create(settings=WebhookHmacSettings(name="Callia Roshod post-call",
                                                                          webhook_url=webhook_url))
            webhook_id = created.webhook_id
            if created.webhook_secret:
                set_env("ELEVENLABS_WEBHOOK_SECRET", created.webhook_secret)
    except ApiError as exc:
        if exc.status_code not in (401, 403):
            raise
        # The API key may lack webhook permissions. The worker then fetches each finished call
        # from ElevenLabs about 5 minutes after it ends (backup fetch) instead.
        webhook_id = None
        print("WARNING: no post-call webhook (API key lacks webhook permission). Results arrive by backup fetch.")

    # 3. Pronunciation dictionary ("রোশদ" said as "রশদ"); rules are replaced on every run.
    try:
        pronunciation = pronunciation_locator(client)
    except ApiError as exc:
        if exc.status_code not in (401, 403):
            raise
        pronunciation = None
        print("WARNING: no pronunciation rule (API key lacks pronunciation dictionary permission).")

    conversation_config = ConversationalConfig.model_validate(
        agent_config.conversation_config(settings.public_base_url, secret_id, llm=llm, pronunciation=pronunciation)
    )
    platform = AgentPlatformSettingsRequestModel.model_validate(agent_config.platform_settings(webhook_id))

    if settings.elevenlabs_agent_id:
        client.conversational_ai.agents.update(settings.elevenlabs_agent_id, name=agent_config.AGENT_NAME,
                                               conversation_config=conversation_config, platform_settings=platform)
        print(f"Updated the Roshod agent (model: {llm}).")
    else:
        created = client.conversational_ai.agents.create(name=agent_config.AGENT_NAME,
                                                         conversation_config=conversation_config,
                                                         platform_settings=platform, tags=["callia", "roshod"])
        set_env("ELEVENLABS_AGENT_ID", created.agent_id)
        print("Created the Roshod agent; its ID is saved in .env.")

    # 4. Read it back: end_call must be there, or Callia can never hang up.
    agent_id = settings.elevenlabs_agent_id or created.agent_id
    live = client.conversational_ai.agents.get(agent_id)
    names = [t.name for t in (live.conversation_config.agent.prompt.tools or [])]
    if "end_call" not in names:
        raise SystemExit(f"WARNING: end_call missing from the live agent's tools: {names}")
    print("Tools on the live agent:", ", ".join(names))


if __name__ == "__main__":
    main()
