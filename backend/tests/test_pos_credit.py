"""Spent credit and employee type from the POS."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from app.models import CreditEmployee
from app.services import credit_lists as cl
from app.services import pos_credit as pc
from app.timeutil import DHAKA

OCT, NOV, DEC = date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)
MONTHS = [OCT, NOV, DEC]
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=DHAKA)


def cust(limit, **months):
    c = pc.Customer(limit=Decimal(limit))
    for name, (n, amt) in months.items():
        m = {"oct": OCT, "nov": NOV, "dec": DEC}[name]
        c.buys[m], c.spend[m] = n, Decimal(amt)
    return c


def test_types():
    shop = {OCT, NOV, DEC}
    assert pc.classify(cust(5000), MONTHS, shop, DEC) == "never"
    assert pc.classify(cust(5000, oct=(3, 4000), nov=(2, 3500)), MONTHS, shop, DEC) == "regular"  # Dec not required
    assert pc.classify(cust(5000, nov=(1, 3000)), MONTHS, shop, DEC) == "infrequent"  # one month only
    assert pc.classify(cust(5000, oct=(1, 300), nov=(1, 200)), MONTHS, shop, DEC) == "infrequent"  # a little only
    # A shop whose December credit has not started: judged on Oct and Nov only.
    assert pc.classify(cust(5000, oct=(1, 3000), nov=(1, 3000)), MONTHS, {OCT, NOV}, DEC) == "regular"
    assert pc.classify(cust(5000), MONTHS, set(), DEC) is None  # no credit at all: cannot judge
    # One trip that used the whole credit counts as regular (average 50% over Oct and Nov).
    assert pc.classify(cust(5000, oct=(1, 5000)), MONTHS, shop, DEC) == "regular"
    # Many small trips are still infrequent.
    assert pc.classify(cust(5000, oct=(6, 600), nov=(5, 500)), MONTHS, shop, DEC) == "infrequent"
    assert pc.credit_used(cust(5000, oct=(1, 4000), nov=(1, 3000)), MONTHS, shop, DEC) == Decimal("0.7")
    assert pc.months_back(date(2027, 1, 9), 3) == [NOV, DEC, date(2027, 1, 1)]


class FakePOS:
    def __init__(self, rows):
        self.rows = rows

    async def fetch(self, sql, *args, timeout=60):
        return self.rows


HEAD = "Customer ID,Name,Phone,Credit Balance,Store Code,Employee Type"


async def test_sync_fills_spent_and_type_but_keeps_admin_values(sm):
    csv = "\n".join([HEAD, "1,A,01712345678,5000,SH-004,", "2,B,01712345679,5000,SH-004,",
                     "3,C,01712345670,5000,SH-004,Regular buyer", "4,D,01712345671,5000,SH-004,"])
    async with sm() as s:
        await cl.save(s, cl.parse("x.csv", csv.encode()), "x.csv", {"SH-004": "SHOP4"}, "merge", None)
        await s.commit()
    r = lambda ref, m, amt, n: {"shop": "SH-004", "ref": ref, "lim": Decimal(5000), "m": m, "amt": Decimal(amt), "n": n}
    pos = FakePOS([
        r("1", OCT, 4000, 2), r("1", NOV, 3000, 2), r("1", DEC, 1200, 1),   # regular, spent 1200 this month
        {"shop": "SH-004", "ref": "2", "lim": Decimal(5000), "m": None, "amt": None, "n": None},  # never
        r("3", NOV, 100, 1),                                                  # admin said regular: kept
        r("9", OCT, 100, 1),                                                  # not on our list
    ])
    async with sm() as s:
        res = await pc.sync(s, pos, NOW)
        await s.commit()
        a, b, c, d = [await s.get(CreditEmployee, f"SH-004-{i}") for i in (1, 2, 3, 4)]
    assert (res.matched, res.unmatched) == (3, 1)
    assert (a.spent_amount, a.spent_source, a.buyer_type, a.buyer_type_source) == (Decimal("1200.00"), "pos", "regular", "pos")
    assert (a.used_pct_3m, b.used_pct_3m, c.used_pct_3m, d.used_pct_3m) == (Decimal("70.0"), Decimal("0.0"), Decimal("1.0"), None)
    assert (b.spent_amount, b.buyer_type) == (Decimal("0.00"), "never")
    assert (c.buyer_type, c.buyer_type_source, c.spent_amount) == ("regular", "upload", Decimal("0.00"))
    assert d.spent_amount is None and d.buyer_type is None  # not in the POS: unknown
    async with sm() as s:
        assert (await pc.last_status(s))["matched"] == 3
