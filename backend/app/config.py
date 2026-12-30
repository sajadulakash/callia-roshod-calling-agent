"""Settings read from the environment (.env). Secrets live only here, never in the browser."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
ENV_FILE = ROOT_DIR / ".env"

# Agent IDs that belong to the OLD shopkeeper Callia. Setup refuses to touch them,
# and calls are never started with them.
OLD_AGENT_IDS = frozenset({"agent_6101m9ant3dsfb4a1w7epnrwz1fh"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"

    database_url: str = "postgresql+asyncpg://callia@127.0.0.1:5433/callia"

    # Roshod's own database. Read-only. "sample" = made-up data for development.
    # Employees and credit: "sample" (made up), "upload" (admin-uploaded credit lists) or "live".
    roshod_source: Literal["sample", "upload", "live"] = "sample"
    roshod_database_url: str = ""
    # Longest wait for Roshod during a call before the tool answers UNAVAILABLE.
    roshod_timeout_seconds: float = 0.8
    # Branches and prices: "sample" (made up) or "chainlink" (the POS database at ANALYST_RO_URL).
    price_source: Literal["sample", "chainlink"] = "sample"
    analyst_ro_url: str = ""
    price_cache_seconds: float = 120  # the guide allows a few minutes at most
    price_timeout_seconds: float = 6  # a cold shop list takes about 0.5 s

    elevenlabs_api_key: str = ""
    elevenlabs_agent_id: str = ""
    # Model for the agent: claude-opus-5-5 (default), or claude-sonnet-5-5 / claude-haiku-5-5 to compare speed.
    agent_llm: str = "claude-opus-5-5"
    elevenlabs_phone_number_id: str = ""
    elevenlabs_webhook_secret: str = ""
    agent_tool_secret: str = ""

    # Call audio is saved here (relative paths are under the project folder).
    recordings_dir: str = "recordings"

    twilio_account_sid: str = ""
    twilio_auth_token: str = ""

    session_secret: str = "change-me-in-.env"
    # The one dashboard login.
    admin_email: str = "admin@callia.local"
    admin_password: str = ""
    public_base_url: str = ""
    frontend_origin: str = "http://localhost:5173"
    # Cookies are Secure (HTTPS only) except on a developer's own machine.
    cookie_secure: bool = False

    # Master safety switch in the server config. While false, nothing is dialled.
    calls_enabled: bool = False
    # "simulate" = fake calls that never leave this computer (for testing the system).
    # "elevenlabs" = real phone calls through ElevenLabs + Twilio.
    telephony: Literal["simulate", "elevenlabs"] = "simulate"
    # Outside production only these numbers can be dialled (comma separated, +880 form).
    test_number_allowlist: str = ""

    # For the sample data only: put the team's own phones here, e.g. "E1=+8801XXXXXXXXX,E2=..."
    sample_phone_overrides: str = ""

    @field_validator("test_number_allowlist", "sample_phone_overrides")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @property
    def allowlist(self) -> set[str]:
        from .phone import normalize_bd_mobile

        numbers = (normalize_bd_mobile(n) for n in self.test_number_allowlist.split(","))
        return {n for n in numbers if n}

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def check_safe(self) -> None:
        """Refuse dangerous combinations at start-up."""
        if self.elevenlabs_agent_id in OLD_AGENT_IDS:
            raise RuntimeError(
                "ELEVENLABS_AGENT_ID is the OLD shopkeeper agent. Use the new Roshod agent's ID."
            )
        if self.is_production and self.roshod_source == "sample":
            raise RuntimeError("Production cannot run on sample data (sample phone numbers are made up).")
        if self.is_production and self.session_secret == "change-me-in-.env":
            raise RuntimeError("Set SESSION_SECRET in .env before running in production.")
        if self.is_production and len(self.admin_password) < 12:
            raise RuntimeError("Set ADMIN_PASSWORD in .env (at least 12 characters) before running in production.")


@lru_cache
def get_settings() -> Settings:
    return Settings()


def recordings_path(settings: "Settings | None" = None) -> Path:
    p = Path((settings or get_settings()).recordings_dir)
    return p if p.is_absolute() else ROOT_DIR / p
