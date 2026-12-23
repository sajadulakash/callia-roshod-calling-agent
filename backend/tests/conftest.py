"""Test setup: a separate database (callia_test), sample Roshod data on a fixed date,
and a fake phone system. No real call can be made from the tests.
"""

from __future__ import annotations

import os
from datetime import datetime

os.environ.update(
    APP_ENV="test",
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://callia@127.0.0.1:5433/callia_test"),
    ROSHOD_SOURCE="sample",
    PRICE_SOURCE="sample",
    ANALYST_RO_URL="",
    CALLS_ENABLED="true",
    TELEPHONY="simulate",
    AGENT_TOOL_SECRET="test-tool-secret-0123456789abcdef",
    ELEVENLABS_WEBHOOK_SECRET="test-webhook-secret",
    ELEVENLABS_API_KEY="",
    ELEVENLABS_AGENT_ID="",
    TWILIO_ACCOUNT_SID="",
    TWILIO_AUTH_TOKEN="",
    SESSION_SECRET="test-session-secret",
    TEST_NUMBER_ALLOWLIST="",
    SAMPLE_PHONE_OVERRIDES="",
    FRONTEND_ORIGIN="",
)

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.config import BACKEND_DIR, get_settings  # noqa: E402
from app.roshod import set_source  # noqa: E402
from app.roshod.sample import SampleRoshodSource  # noqa: E402
from app.timeutil import DHAKA  # noqa: E402
from app.voice.telephony import Started, Status, set_telephony  # noqa: E402

# Tuesday 22 December 2026, 11:00 in Bangladesh: inside calling hours.
TODAY = datetime(2026, 12, 22, 11, 0, tzinfo=DHAKA).date()
NOW = datetime(2026, 12, 22, 11, 0, tzinfo=DHAKA)

TABLES = "credit_employees, credit_uploads, worker_heartbeat, product_aliases, activity_log, settings, calls, callbacks, campaigns, call_permissions, staff_users"


class FakeTelephony:
    """Records every dial. Status is whatever the test sets."""

    def __init__(self) -> None:
        self.dialled: list[str] = []
        self.variables: list[dict] = []
        self.status: dict[str, str] = {}
        self.hung_up: list[str] = []
        self.fail_with: Exception | None = None
        self.n = 0

    async def start_call(self, to_number, dynamic_variables, max_call_seconds):
        if self.fail_with:
            raise self.fail_with
        self.n += 1
        self.dialled.append(to_number)
        self.variables.append(dynamic_variables)
        sid = f"CA{self.n:04d}"
        self.status[sid] = "ringing"
        return Started(f"conv_{self.n:04d}", sid)

    async def get_status(self, call_sid):
        st = self.status.get(call_sid)
        return Status(st, f"fake:{st}", 30 if st == "completed" else None) if st else None

    async def hangup(self, call_sid):
        self.hung_up.append(call_sid)
        if self.status.get(call_sid) in ("ringing", "in-progress"):
            self.status[call_sid] = "completed"

    async def get_conversation(self, conversation_id):
        return getattr(self, "conversations", {}).get(conversation_id)


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    get_settings.cache_clear()
    url = get_settings().database_url

    async def reset():
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await engine.dispose()

    import asyncio

    asyncio.run(reset())
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["url"] = url
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    yield


@pytest.fixture
async def sm():
    from app.db import dispose_engine, sessionmaker

    await dispose_engine()
    factory = sessionmaker()
    async with factory() as s:
        await s.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        await s.commit()
    yield factory
    await dispose_engine()


@pytest.fixture
def roshod():
    source = SampleRoshodSource(phone_overrides="", today=TODAY)
    set_source(source)
    yield source
    set_source(None)


@pytest.fixture
def phone():
    fake = FakeTelephony()
    set_telephony(fake)
    yield fake
    set_telephony(None)


@pytest.fixture
async def seeded(sm, roshod):
    """Settings on, sample aliases, campaigns for the fixed month, E6 on do-not-call."""
    from scripts.seed_sample import seed
    from app.services import app_settings
    from app.models import Campaign

    async with sm() as s:
        await seed(s)
        await s.flush()
        # Campaign dates follow the fixed test month, not the real one.
        for c in (await s.execute(text("SELECT id FROM campaigns"))).scalars():
            obj = await s.get(Campaign, c)
            obj.starts_on, obj.ends_on = TODAY.replace(day=1), TODAY.replace(day=31)
        await app_settings.update(s, {"master_switch": True, "auto_calling": True}, "test")
        await s.commit()
    return sm
