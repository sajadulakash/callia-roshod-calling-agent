"""Fill spent credit and employee type from the Chainlink POS (read-only).

Where the data is (found 2026-12-23):
- pos_customers: one row per credit customer; company_ref_id = the Customer ID on the credit
  lists, created_at_shop_id -> shops.code = the Store Code (SH-xxx).
- pos_credit_transactions: txn_type 'spend' (amount < 0) for every credit purchase and
  'refund_credit' (amount > 0) for returns. Net spend = -sum(amount) of the two.

Spent this month = net credit spend since the 1st (Bangladesh time).

Employee type, from how much of their credit they use, not how often they buy (one trip that
uses the whole credit is as regular as five small ones). Over the last three months (this month
and the two before it), only months in which the shop's credit was running count (some shops
start a month's credit late), and the current, unfinished month only counts when it is the only one:
- credit used = average over those months of (net credit spend / credit limit)
- never:      no credit purchase at all in those months
- regular:    credit used >= REGULAR_SHARE (50%)
- infrequent: bought something, but used less than that
The credit limit is the customer's current one: the POS month-close records follow each shop's
own cycle (ending mid-month) and miss some months, so they do not line up with calendar months.

Values the admin set (from an upload or by hand) are never overwritten.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import bindparam, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import CreditEmployee, Setting
from ..timeutil import DHAKA, month_start, today_dhaka

log = logging.getLogger("callia.pos_credit")

REGULAR_SHARE = Decimal("0.50")  # regular = uses at least half of the credit on average
STATUS_KEY = "pos_credit_sync"

HISTORY_SQL = """
WITH cust AS (
  SELECT c.id, s.code AS shop, c.company_ref_id AS ref, c.credit_limit AS lim
  FROM pos_customers c
  JOIN shops s ON s.id = c.created_at_shop_id
  WHERE c.customer_type = 'credit' AND c.company_ref_id IS NOT NULL
    AND s.chain = 'roshod' AND s.code = ANY($1::text[])
), tx AS (
  SELECT t.customer_id,
         date_trunc('month', t.created_at AT TIME ZONE 'Asia/Dhaka')::date AS m,
         -SUM(t.amount) AS amt,
         COUNT(*) FILTER (WHERE t.txn_type = 'spend') AS n
  FROM pos_credit_transactions t
  JOIN cust ON cust.id = t.customer_id
  WHERE t.txn_type IN ('spend', 'refund_credit') AND t.created_at >= $2
  GROUP BY 1, 2
)
SELECT cust.shop, cust.ref, cust.lim, tx.m, tx.amt, tx.n
FROM cust LEFT JOIN tx ON tx.customer_id = cust.id
"""


def months_back(today: date, n: int) -> list[date]:
    """The 1st of this month and the n-1 months before it, oldest first."""
    m = month_start(today)
    out = [m]
    for _ in range(n - 1):
        m = date(m.year - 1, 12, 1) if m.month == 1 else date(m.year, m.month - 1, 1)
        out.append(m)
    return list(reversed(out))


@dataclass
class Customer:
    limit: Decimal | None = None
    spend: dict = field(default_factory=lambda: defaultdict(Decimal))  # month -> net amount
    buys: dict = field(default_factory=lambda: defaultdict(int))  # month -> number of purchases


def credit_used(c: Customer, months: list[date], shop_months: set[date], current: date) -> Decimal | None:
    """Average share of the credit limit used per month (0.5 = half), or None if unknown."""
    counted = [m for m in months if m in shop_months]
    if not counted or not c.limit or c.limit <= 0:
        return None
    finished = [m for m in counted if m != current] or counted
    spent = sum((max(Decimal(0), c.spend.get(m, Decimal(0))) for m in finished), Decimal(0))
    return spent / len(finished) / Decimal(c.limit)


def classify(c: Customer, months: list[date], shop_months: set[date], current: date) -> str | None:
    counted = [m for m in months if m in shop_months]
    if not counted:
        return None  # the shop's credit was not running at all: cannot judge
    if not any(c.buys.get(m, 0) > 0 for m in counted):
        return "never"
    used = credit_used(c, months, shop_months, current)
    if used is None:
        return "infrequent"  # bought, but no credit limit to compare with
    return "regular" if used >= REGULAR_SHARE else "infrequent"


@dataclass
class SyncResult:
    matched: int = 0
    spent_set: int = 0
    type_set: int = 0
    types: dict = field(default_factory=dict)
    unmatched: int = 0


async def sync(session: AsyncSession, prices, now: datetime) -> SyncResult:
    """Read the POS and update this month's credit-list employees. `prices` is ChainlinkPrices."""
    today = today_dhaka(now)
    months = months_back(today, 3)
    current = months[-1]
    local = (await session.execute(
        select(CreditEmployee.id, CreditEmployee.store_code, CreditEmployee.customer_id)
    )).all()
    if not local:
        return SyncResult()
    shops = sorted({r.store_code for r in local})
    since = datetime.combine(months[0], datetime.min.time(), DHAKA)
    rows = await prices.fetch(HISTORY_SQL, shops, since, timeout=120)

    customers: dict[tuple[str, str], Customer] = defaultdict(Customer)
    shop_months: dict[str, set[date]] = defaultdict(set)
    for r in rows:
        c = customers[(r["shop"], r["ref"])]
        if r["lim"] is not None:
            c.limit = Decimal(r["lim"])
        if r["m"] is not None:
            c.spend[r["m"]] += Decimal(r["amt"] or 0)
            c.buys[r["m"]] += int(r["n"] or 0)
            if r["n"]:
                shop_months[r["shop"]].add(r["m"])

    spent_rows, type_rows, result = [], [], SyncResult()
    counts: dict[str, int] = defaultdict(int)
    for emp_id, shop, ref in local:
        c = customers.get((shop, ref))
        if c is None:
            result.unmatched += 1
            continue
        result.matched += 1
        spent = max(Decimal(0), c.spend.get(current, Decimal(0))).quantize(Decimal("0.01"))
        used = credit_used(c, months, shop_months[shop], current)
        spent_rows.append({"eid": emp_id, "spent": spent, "buys": sum(c.buys.get(m, 0) for m in months),
                           "used": (used * 100).quantize(Decimal("0.1")) if used is not None else None})
        kind = classify(c, months, shop_months[shop], current)
        if kind:
            type_rows.append({"eid": emp_id, "kind": kind})
            counts[kind] += 1

    t = CreditEmployee.__table__  # plain table: one executemany, not per-row ORM updates
    if spent_rows:
        # Purchase count is plain POS data: always refreshed.
        await session.execute(update(t).where(t.c.id == bindparam("eid"))
                              .values(buys_3m=bindparam("buys"), used_pct_3m=bindparam("used")), spent_rows)
        stmt = (update(t)
                .where(t.c.id == bindparam("eid"), (t.c.spent_source.is_(None)) | (t.c.spent_source == "pos"))
                .values(spent_amount=bindparam("spent"), spent_source="pos"))
        await session.execute(stmt, spent_rows)
        result.spent_set = len(spent_rows)
    if type_rows:
        stmt = (update(t)
                .where(t.c.id == bindparam("eid"),
                       (t.c.buyer_type_source.is_(None)) | (t.c.buyer_type_source == "pos"))
                .values(buyer_type=bindparam("kind"), buyer_type_source="pos"))
        await session.execute(stmt, type_rows)
        result.type_set = len(type_rows)
    result.types = dict(counts)

    status = {"at": now.isoformat(), "matched": result.matched, "unmatched": result.unmatched,
              "types": result.types, "months": [m.isoformat() for m in months]}
    row = await session.get(Setting, STATUS_KEY)
    if row is None:
        session.add(Setting(key=STATUS_KEY, value=status, changed_by="pos-sync"))
    else:
        row.value, row.changed_by, row.changed_at = status, "pos-sync", now
    log.info("POS credit sync: %d matched, %d not found, types %s", result.matched, result.unmatched, result.types)
    return result


def prices_db(source):
    """The Chainlink connection behind the current data source, or None (sample prices)."""
    prices = getattr(source, "prices", None)
    return prices if prices is not None and hasattr(prices, "fetch") else None


async def last_status(session: AsyncSession) -> dict | None:
    row = await session.get(Setting, STATUS_KEY)
    return row.value if row else None
