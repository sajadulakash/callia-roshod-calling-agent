"""Fill Callia's database for development: default settings, product aliases, sample campaigns,
and E6 on do-not-call (handoff section 17). Safe to run more than once.

    python -m scripts.seed_sample
"""

from __future__ import annotations

import asyncio
from calendar import monthrange
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db import dispose_engine, sessionmaker
from app.models import Campaign, CallPermission, ProductAlias, StaffUser
from app.roshod import branch_for_sample
from app.roshod.sample import SAMPLE_ALIASES
from app.services import app_settings
from app.timeutil import today_dhaka

SYSTEM_EMAIL = "system@callia.local"


async def seed(session) -> dict:
    await app_settings.ensure_defaults(session)

    for product_id, aliases in SAMPLE_ALIASES.items():
        for alias in aliases:
            await session.execute(
                insert(ProductAlias).values(product_id=product_id, alias=alias).on_conflict_do_nothing()
            )

    # Campaigns need a creator. Use a disabled system account that can never log in.
    system = await session.scalar(select(StaffUser).where(StaffUser.email == SYSTEM_EMAIL))
    if system is None:
        system = StaffUser(email=SYSTEM_EMAIL, full_name="System (sample data)",
                           password_hash="(no login)",
                           role="staff", is_active=False)
        session.add(system)
        await session.flush()

    today = today_dhaka()
    first = today.replace(day=1)
    last = today.replace(day=monthrange(today.year, today.month)[1])
    created = 0
    for name, ctype, basis, threshold, discount, reward in [
        ("ডিসেম্বর লটারি (হামিম)", "lottery", "cumulative", 500, None, "লটারিতে অংশ নিতে পারবেন"),
        ("৩০০০ টাকায় ১০০ ছাড় (হামিম)", "flat_discount", "per_purchase", 3000, 100, "বিলে ১০০ টাকা কম দিতে হবে"),
    ]:
        exists = await session.scalar(select(Campaign).where(Campaign.name == name, Campaign.stopped_at.is_(None),
                                                             Campaign.ends_on >= today))
        if exists:
            continue
        session.add(Campaign(name=name, branch_id=branch_for_sample("HAMIM"), type=ctype, basis=basis, threshold=Decimal(threshold),
                             discount_amount=Decimal(discount) if discount else None, reward_text_bn=reward,
                             starts_on=first, ends_on=last, created_by=system.id))
        created += 1

    await session.execute(
        insert(CallPermission)
        .values(employee_id="E6", do_not_call=True, calling_enabled=True, reason="Sample: asked not to be called",
                changed_by="system")
        .on_conflict_do_nothing()
    )
    return {"campaigns_created": created}


async def main() -> None:
    if get_settings().roshod_source != "sample":
        raise SystemExit("seed_sample is only for ROSHOD_SOURCE=sample.")
    async with sessionmaker()() as session:
        result = await seed(session)
        await session.commit()
    await dispose_engine()
    print("Sample data ready:", result)


if __name__ == "__main__":
    asyncio.run(main())
