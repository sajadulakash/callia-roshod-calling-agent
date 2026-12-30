"""Uploaded monthly credit lists: reading, saving, monthly purge, and how Callia uses them."""

from __future__ import annotations

import io
from datetime import datetime
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import func, select, update

from app.main import app
from app.models import CreditEmployee
from app.roshod import set_source
from app.roshod.base import Branch
from app.roshod.composite import CompositeSource
from app.roshod.uploaded import UploadedEmployees
from app.services import credit_lists as cl
from app.services import pitch
from app.timeutil import DHAKA, now_utc

HEAD = "Customer ID,Customer Gender,Name,Phone,Address,Customer City,Credit Balance,Expire Date,Store Code,Customer Type"
CSV = "\n".join([
    HEAD,
    "900001,Male,Md. Kamal Hossain ,01712345678,Engineering,Gazipur,3182.2200000000003,2099-12-31,SH-004,credit",
    "TST00002,Female,MOSA. SAMIRA KHATUN,1912345678,Trimming,Savar,8575.677419354839,2099-12-31,SH-004,credit",
    "100,Male,Typo Number,017123456789,Cutting,Gazipur,4000,2099-12-31,SH-004,credit",
    "100,Male,Typo Number Fixed,01812345678,Cutting,Gazipur,4100,2099-12-31,SH-004,credit",  # same ID: later wins
    ",Male,No Id,01912345678,X,Gazipur,100,2099-12-31,SH-004,credit",  # skipped
    "200,Female,Other Shop,01612345678,X,Savar,5000,2099-12-31,SH-005,credit",
])


def parsed(text=CSV):
    return cl.parse("list.csv", text.encode())


def test_reads_rows_phones_names_and_duplicates():
    p = parsed()
    assert (p.total, len(p.rows), p.skipped, p.duplicate_ids, p.bad_phone) == (6, 4, 1, 1, 0)
    kamal, samira, typo, other = p.rows
    assert kamal.phone == "+8801712345678" and kamal.credit_balance == Decimal("3182.22") and kamal.name == "Md. Kamal Hossain"
    assert samira.phone == "+8801912345678"  # Excel dropped the leading 0
    assert samira.name == "Mosa. Samira Khatun"
    assert typo.name == "Typo Number Fixed" and typo.credit_balance == 4100
    assert cl.spoken_name(kamal.name) == "Kamal Hossain" and cl.spoken_name(samira.name) == "Samira Khatun"


def test_bad_phone_is_kept_but_has_no_number():
    p = parsed("\n".join([HEAD, "100,Male,Typo,017123456789,X,Y,4000,2099-12-31,SH-004,credit"]))
    assert p.rows[0].phone is None and p.bad_phone == 1


def test_missing_columns_are_reported():
    with pytest.raises(cl.CreditListError, match="Missing columns: Phone"):
        cl.parse("x.csv", b"Customer ID,Name,Credit Balance,Store Code\n1,A,10,SH-004\n")
    with pytest.raises(cl.CreditListError):
        cl.parse("x.pdf", b"%PDF")


def test_reads_excel_with_number_cells():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(HEAD.split(","))
    ws.append(["ESL00025", "Male", "Robiul Islam", 1712345678, "Packing", "Savar", 9047.290322580646,
               datetime(2099, 12, 31), "SH-005", "credit"])
    buf = io.BytesIO()
    wb.save(buf)
    row = cl.parse("list.xlsx", buf.getvalue()).rows[0]
    assert row.phone == "+8801712345678" and row.credit_balance == Decimal("9047.29") and row.store_code == "SH-005"
    assert row.expires_on.isoformat() == "2099-12-31"


BRANCHES = {"SH-004": "SHOP4", "SH-005": "SHOP5"}


async def count(sm, **where):
    async with sm() as s:
        q = select(func.count()).select_from(CreditEmployee)
        for k, v in where.items():
            q = q.where(getattr(CreditEmployee, k) == v)
        return await s.scalar(q)


async def test_merge_updates_and_adds_replace_removes_the_rest(sm):
    async with sm() as s:
        await cl.save(s, parsed(), "first.csv", BRANCHES, "merge", None)
        await s.commit()
    assert await count(sm, store_code="SH-004") == 3 and await count(sm, store_code="SH-005") == 1

    second = "\n".join([HEAD, "900001,Male,Md. Kamal Hossain,01712345678,X,Y,5000,2099-12-31,SH-004,credit",
                        "999,Male,New Person,01512345678,X,Y,2000,2099-12-31,SH-004,credit"])
    async with sm() as s:
        await cl.save(s, parsed(second), "second.csv", BRANCHES, "merge", None)
        await s.commit()
        kamal = await s.get(CreditEmployee, "SH-004-900001")
        assert kamal.credit_balance == 5000 and kamal.branch_id == "SHOP4"
    assert await count(sm, store_code="SH-004") == 4  # 3 kept/updated + 1 new

    async with sm() as s:
        await cl.save(s, parsed(second), "second.csv", BRANCHES, "replace", None)
        await s.commit()
    assert await count(sm, store_code="SH-004") == 2  # only this file's people
    assert await count(sm, store_code="SH-005") == 1  # other shops untouched


async def test_unknown_store_code_is_refused(sm):
    async with sm() as s:
        with pytest.raises(cl.CreditListError, match="Unknown store code: SH-005"):
            await cl.save(s, parsed(), "x.csv", {"SH-004": "SHOP4"}, "merge", None)


async def test_last_months_lists_are_deleted_on_the_first(sm):
    async with sm() as s:
        await cl.save(s, parsed(), "x.csv", BRANCHES, "merge", None)
        await s.commit()
        # Pretend everything was uploaded on 31 December.
        await s.execute(update(CreditEmployee).values(updated_at=datetime(2026, 12, 31, 22, 0, tzinfo=DHAKA)))
        await s.commit()
        assert await cl.purge_expired(s, datetime(2026, 12, 31, 23, 59, tzinfo=DHAKA)) == 0
        assert await cl.purge_expired(s, datetime(2027, 1, 1, 0, 1, tzinfo=DHAKA)) == 4
        await s.commit()
    assert await count(sm) == 0


async def test_uploaded_employees_source(sm):
    async with sm() as s:
        await cl.save(s, parsed(), "x.csv", BRANCHES, "merge", None)
        await s.commit()
    src = UploadedEmployees()
    page = await src.list_employees("SHOP4")
    assert page.total == 3 and {e.honorific for e in page.items} == {"ভাই", "আপা"}
    assert (await src.list_employees(search="samira")).total == 1
    e = await src.get_employee("SH-004-900001")
    assert e.phone == "+8801712345678" and e.branch_id == "SHOP4"
    credit = await src.get_credit("SH-004-900001")
    assert credit.balance == Decimal("3182.22") and credit.additions[0].amount == credit.balance
    assert await src.get_purchases("SH-004-900001", None, None) == []

    # Expired rows and old uploads are not used even before the purge runs.
    async with sm() as s:
        await s.execute(update(CreditEmployee).where(CreditEmployee.customer_id == "200")
                        .values(expires_on=datetime(2020, 1, 31).date()))
        await s.execute(update(CreditEmployee).where(CreditEmployee.customer_id == "100")
                        .values(updated_at=datetime(2020, 1, 1, tzinfo=DHAKA)))
        await s.commit()
    assert await src.get_employee("SH-005-200") is None and await src.get_employee("SH-004-100") is None


async def test_pitch_never_claims_spending_it_does_not_know(sm):
    async with sm() as s:
        await cl.save(s, parsed(), "x.csv", BRANCHES, "merge", None)
        await s.commit()
        ctx = await pitch.build_context(s, UploadedEmployees(), "SH-004-900001", "SHOP4", now_utc())
    assert ctx["pitch"] == "CREDIT_REMINDER" and ctx["spending_known"] is False
    assert ctx["credit_this_month"] == 3182.22 and "credit_left" not in ctx


class FakePrices:
    async def ping(self):
        return True

    async def list_branches(self):
        return [Branch("SHOP4", "Norp Knit Unit-2", "SH-004 · Gazipur", "SH-004"),
                Branch("SHOP5", "Everbright Sweater Ltd.", "SH-005 · Savar", "SH-005")]

    async def catalog(self, shop_id):
        return []

    def prefetch(self, shop_id):
        pass


async def test_upload_endpoint_and_summary(sm, phone):
    from app.config import get_settings

    set_source(CompositeSource(UploadedEmployees(), FakePrices()))
    st = get_settings()
    old = (st.admin_email, st.admin_password)
    st.admin_email, st.admin_password = "admin@x.test", "correct horse battery"
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            r = await api.post("/api/auth/login", json={"email": "admin@x.test", "password": "correct horse battery"})
            assert r.status_code == 200
            api.headers["X-CSRF-Token"] = api.cookies.get("callia_csrf")
            files = {"file": ("norp.csv", CSV.encode(), "text/csv")}
            none = await api.post("/api/credit-lists/upload", files=files, data={"mode": "merge"})
            assert none.status_code == 400 and none.json()["code"] == "BRANCH_REQUIRED"
            # The chosen branch wins over the file's Store Code column: all rows go to Everbright.
            r = await api.post("/api/credit-lists/upload", files={"file": ("norp.csv", CSV.encode(), "text/csv")},
                               data={"mode": "merge", "branch_id": "SHOP5"})
            assert r.status_code == 200, r.text
            assert r.json()["rows_imported"] == 4 and r.json()["store_codes"] == "SH-005"
            summary = (await api.get("/api/credit-lists")).json()
            by_code = {b["store_code"]: b["employees"] for b in summary["branches"]}
            assert by_code.get("SH-005") == 4 and not by_code.get("SH-004") and len(summary["uploads"]) == 1
            assert (await api.get("/api/employees", params={"branch_id": "SHOP5"})).json()["total"] == 4
            # No Store Code column is needed when a branch is chosen.
            no_code = "Customer ID,Name,Phone,Credit Balance\n555,Rina,01712345670,900\n"
            r = await api.post("/api/credit-lists/upload", files={"file": ("n.csv", no_code.encode(), "text/csv")},
                               data={"mode": "merge", "branch_id": "SHOP4"})
            assert r.status_code == 200 and r.json()["store_codes"] == "SH-004", r.text
            bad = await api.post("/api/credit-lists/upload", files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")},
                                 data={"branch_id": "SHOP4"})
            assert bad.status_code == 400 and "Missing columns" in bad.json()["message"]
            wrong = await api.post("/api/credit-lists/upload", files=files, data={"branch_id": "NOPE"})
            assert wrong.status_code == 400 and wrong.json()["code"] == "BAD_BRANCH"
    finally:
        st.admin_email, st.admin_password = old
        set_source(None)


# ---------- spent credit and employee type ----------
HEAD2 = HEAD + ",Spent Credit,Employee Type"
CSV2 = "\n".join([
    HEAD2,
    "900001,Male,Md. Kamal Hossain,01712345678,X,Y,3000,2099-12-31,SH-004,credit,1200,Regular buyer",
    "TST00002,Female,Samira,01912345678,X,Y,5000,2099-12-31,SH-004,credit,,never",
    "300,Male,Odd Type,01812345678,X,Y,1000,2099-12-31,SH-004,credit,50,sometimes",
])


def test_reads_spent_and_type_columns():
    p = cl.parse("x.csv", CSV2.encode())
    kamal, samira, odd = p.rows
    assert (kamal.spent_amount, kamal.buyer_type) == (Decimal("1200.00"), "regular")
    assert (samira.spent_amount, samira.buyer_type) == (None, "never")
    assert (odd.spent_amount, odd.buyer_type, p.bad_type) == (Decimal("50.00"), None, 1)
    assert cl.buyer_type("Infrequent Buyer") == "infrequent" and cl.buyer_type("") is None


async def test_spent_gives_credit_left_and_counts_for_total_offers(sm):
    async with sm() as s:
        await cl.save(s, cl.parse("x.csv", CSV2.encode()), "x.csv", BRANCHES, "merge", None)
        await s.commit()
    src = UploadedEmployees()
    assert await src.spending_known("SH-004-900001") and not await src.spending_known("SH-004-TST00002")
    credit = await src.get_credit("SH-004-900001")
    assert credit.balance == Decimal("1800.00") and credit.additions[0].amount == Decimal("3000.00")
    [total] = await src.get_purchases("SH-004-900001", None, None)
    assert total.amount == Decimal("1200.00") and total.total


async def test_empty_cells_and_replace_keep_hand_set_values(sm):
    async with sm() as s:
        await cl.save(s, cl.parse("x.csv", CSV2.encode()), "x.csv", BRANCHES, "merge", None)
        await s.commit()
    src = UploadedEmployees()
    assert await src.set_fields("SH-004-TST00002", {"spent_amount": Decimal("700"), "buyer_type": "infrequent"})
    # A new list without these columns, in replace mode: Samira stays with her hand-set values.
    async with sm() as s:
        await cl.save(s, parsed("\n".join([HEAD, "TST00002,Female,Samira,01912345678,X,Y,5500,2099-12-31,SH-004,credit"])),
                      "y.csv", BRANCHES, "replace", None)
        await s.commit()
        samira = await s.get(CreditEmployee, "SH-004-TST00002")
        assert (samira.credit_balance, samira.spent_amount, samira.spent_source, samira.buyer_type) == \
            (Decimal("5500.00"), Decimal("700.00"), "manual", "infrequent")
    assert await count(sm, store_code="SH-004") == 1


async def test_pitch_uses_spent_type_and_offer_gap(sm):
    from datetime import date

    from app.models import Campaign, StaffUser

    async with sm() as s:
        await cl.save(s, cl.parse("x.csv", CSV2.encode()), "x.csv", BRANCHES, "merge", None)
        user = StaffUser(email="sys@x", full_name="sys", password_hash="-", role="admin")
        s.add(user)
        await s.flush()
        today = cl.today_dhaka()
        s.add(Campaign(name="Lottery", branch_id="SHOP4", type="lottery", basis="cumulative", threshold=Decimal(1500),
                       reward_text_bn="লটারিতে অংশ নিতে পারবেন", starts_on=today.replace(day=1),
                       ends_on=date(today.year, 12, 31) if today.month == 12 else today, created_by=user.id))
        await s.commit()
        ctx = await pitch.build_context(s, UploadedEmployees(), "SH-004-900001", "SHOP4", now_utc())
        assert ctx["spending_known"] is not False and ctx["credit_left"] == 1800 and ctx["spent_this_month"] == 1200
        assert ctx["pitch"] == "CAMPAIGN_GAP" and ctx["buyer_type"] == "regular"
        assert ctx["campaign"]["gap"] == 300 and "আর 300 টাকার" in ctx["campaign"]["progress_bn"]
        assert ctx["campaign"]["sentence_bn"] == "লটারিতে অংশ নিতে পারবেন"
        never = await pitch.build_context(s, UploadedEmployees(), "SH-004-TST00002", "SHOP4", now_utc())
        assert never["pitch"] == "NEVER_SPENT" and never["spending_known"] is False and "credit_left" not in never


async def test_edit_employee_endpoint(sm, phone):
    from app.config import get_settings

    async with sm() as s:
        await cl.save(s, cl.parse("x.csv", CSV2.encode()), "x.csv", BRANCHES, "merge", None)
        await s.commit()
    set_source(CompositeSource(UploadedEmployees(), FakePrices()))
    st = get_settings()
    old = (st.admin_email, st.admin_password)
    st.admin_email, st.admin_password = "admin@x.test", "correct horse battery"
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            await api.post("/api/auth/login", json={"email": "admin@x.test", "password": "correct horse battery"})
            api.headers["X-CSRF-Token"] = api.cookies.get("callia_csrf")
            r = await api.patch("/api/employees/SH-004-TST00002", json={"spent_amount": 2000, "buyer_type": "infrequent"})
            assert r.status_code == 200, r.text
            e = r.json()
            assert e["spending_known"] and e["buyer_type"] == "infrequent" and e["credit_left"] == 3000
            assert e["list_details"]["spent_source"] == "manual"
            assert (await api.patch("/api/employees/SH-004-TST00002", json={"buyer_type": "vip"})).status_code == 400
            r = await api.patch("/api/employees/SH-004-TST00002", json={"spent_amount": None})
            assert r.json()["spending_known"] is False
    finally:
        st.admin_email, st.admin_password = old
        set_source(None)


async def test_upload_fills_new_rows_from_the_pos_straight_away(sm, phone):
    from datetime import date

    from app.config import get_settings
    from app.timeutil import today_dhaka

    this_month = today_dhaka().replace(day=1)

    class PricesWithPOS(FakePrices):
        async def fetch(self, sql, *args, timeout=60):
            # Kamal bought this month; Samira is in the POS but never bought.
            return [
                {"shop": "SH-004", "ref": "900001", "lim": Decimal(5000), "m": this_month, "amt": Decimal(1500), "n": 2},
                {"shop": "SH-004", "ref": "TST00002", "lim": Decimal(5000), "m": None, "amt": None, "n": None},
            ]

    set_source(CompositeSource(UploadedEmployees(), PricesWithPOS()))
    st = get_settings()
    old = (st.admin_email, st.admin_password)
    st.admin_email, st.admin_password = "admin@x.test", "correct horse battery"
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            await api.post("/api/auth/login", json={"email": "admin@x.test", "password": "correct horse battery"})
            api.headers["X-CSRF-Token"] = api.cookies.get("callia_csrf")
            r = await api.post("/api/credit-lists/upload", files={"file": ("new.csv", CSV.encode(), "text/csv")},
                               data={"branch_id": "SHOP4"})
            assert r.status_code == 200, r.text
        async with sm() as s:
            kamal = await s.get(CreditEmployee, "SH-004-900001")
            samira = await s.get(CreditEmployee, "SH-004-TST00002")
            # 1,500 of 5,000 = 30% used: under half, so infrequent.
            assert (kamal.spent_amount, kamal.spent_source, kamal.buyer_type) == (Decimal("1500.00"), "pos", "infrequent")
            assert kamal.used_pct_3m == Decimal("30.0")
            assert (samira.spent_amount, samira.buyer_type) == (Decimal("0.00"), "never")
    finally:
        st.admin_email, st.admin_password = old
        set_source(None)


async def test_filter_by_share_of_this_months_credit_spent(sm):
    async with sm() as s:
        await cl.save(s, parsed(), "x.csv", BRANCHES, "merge", None)
        # Kamal: 3182.22 credit, 65% spent. Samira: 8575.68 credit, 10% spent. The third: spending unknown.
        await s.execute(update(CreditEmployee).where(CreditEmployee.customer_id == "900001")
                        .values(spent_amount=Decimal("2068.44")))
        await s.execute(update(CreditEmployee).where(CreditEmployee.customer_id == "TST00002")
                        .values(spent_amount=Decimal("857.57")))
        await s.commit()
    src = UploadedEmployees()
    names = lambda page: {e.name for e in page.items}
    assert names(await src.list_employees(spent_pct=(60, 70))) == {"Md. Kamal Hossain"}
    assert (await src.list_employees(spent_pct=(None, 20))).total == 1
    assert (await src.list_employees(spent_pct=(0, None))).total == 2  # unknown spending is left out
    assert (await src.list_employees("SHOP4", spent_pct=(80, 100))).total == 0


def test_short_name_is_the_one_name_people_are_called_by():
    cases = {"Md. Abul Kashem": "Kashem", "Mosa. Samira Khatun": "Samira", "Al Amin": "Al Amin",
             "Md. Kamal Hossain": "Kamal", "Shahida Begum": "Shahida", "Mohammad Ali": "Ali",
             "Sumi Rani Das": "Sumi", "Md. A. K.": "A. K."}
    assert {n: cl.short_name(n) for n in cases} == cases
