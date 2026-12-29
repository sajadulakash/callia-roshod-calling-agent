"""Made-up Roshod data for development (handoff section 17, "Sample data to create").

Dates are relative to today, so campaigns and "this month" always work.
Phone numbers are fake. They can never be dialled: outside production only
TEST_NUMBER_ALLOWLIST numbers are called, and production refuses sample data.
Put the team's own phones in SAMPLE_PHONE_OVERRIDES to test real calls.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from ..phone import normalize_bd_mobile
from ..timeutil import today_dhaka
from .base import Branch, BranchPrice, Credit, CreditAddition, Employee, Page, Purchase

D = Decimal

BRANCHES = [
    Branch("HAMIM", "হামিম শাখা", "Hamim Group"),
    Branch("RUPSHI", "রূপসী শাখা", "Rupshi"),
]

# id, name, honorific, fake phone, branch
_EMPLOYEES = [
    ("E1", "রহিম", "ভাই", "01700000001", "HAMIM"),
    ("E2", "করিম", "ভাই", "01700000002", "HAMIM"),
    ("E3", "সালমা", "আপা", "01700000003", "HAMIM"),
    ("E4", "নাসরিন", "আপা", "01700000004", "RUPSHI"),
    ("E5", "জসিম", "ভাই", "01700000005", "HAMIM"),
    ("E6", "রফিক", "ভাই", "01700000006", "RUPSHI"),
    ("E7", "শাহানা", "আপা", "01700000007", "RUPSHI"),
    ("E8", "আলমগীর", "ভাই", "12345", "HAMIM"),  # invalid number on purpose
]

# product id, name_bn, name_en, pack, mrp, {branch: (price, available)}
_PRODUCTS = [
    ("P-CHIPS", "চিপস", "Chips", "৪০ গ্রাম", 15, {"HAMIM": (14, True), "RUPSHI": (13, True)}),
    ("P-OIL1", "সয়াবিন তেল", "Soybean oil", "১ লিটার", 190, {"HAMIM": (182, True), "RUPSHI": (183, True)}),
    ("P-OIL2", "সয়াবিন তেল", "Soybean oil", "২ লিটার", 378, {"HAMIM": (362, True), "RUPSHI": (365, True)}),
    ("P-OIL5", "সয়াবিন তেল", "Soybean oil", "৫ লিটার", 890, {"HAMIM": (850, True), "RUPSHI": (855, False)}),
    ("P-SUGAR", "চিনি", "Sugar", "১ কেজি", 130, {"HAMIM": (120, True), "RUPSHI": (122, True)}),
    ("P-RICE5", "মিনিকেট চাল", "Miniket rice", "৫ কেজি", 420, {"HAMIM": (395, True)}),  # Hamim only
    ("P-LENTIL", "মসুর ডাল", "Red lentils", "১ কেজি", 140, {"HAMIM": (130, True), "RUPSHI": (132, True)}),
    ("P-SOAP", "সাবান", "Soap", "১০০ গ্রাম", 45, {"HAMIM": (42, True), "RUPSHI": (42, True)}),
    ("P-SALT", "লবণ", "Salt", "১ কেজি", 42, {"HAMIM": (40, False), "RUPSHI": (39, True)}),
    ("P-MILK", "গুঁড়া দুধ", "Milk powder", "৫০০ গ্রাম", 450, {"HAMIM": (430, True), "RUPSHI": (432, True)}),
]

# Short spoken names Callia should understand. Loaded into product_aliases by seed_sample.py.
SAMPLE_ALIASES = {
    "P-CHIPS": ["চিপস", "chips", "চিপ্স"],
    "P-OIL1": ["তেল", "সয়াবিন", "soyabin", "oil", "tel"],
    "P-OIL2": ["তেল", "সয়াবিন", "soyabin", "oil", "tel"],
    "P-OIL5": ["তেল", "সয়াবিন", "soyabin", "oil", "tel"],
    "P-SUGAR": ["চিনি", "sugar", "chini"],
    "P-RICE5": ["চাল", "মিনিকেট", "rice", "chal"],
    "P-LENTIL": ["ডাল", "মসুর", "dal", "daal"],
    "P-SOAP": ["সাবান", "soap", "saban"],
    "P-SALT": ["লবণ", "নুন", "salt", "lobon"],
    "P-MILK": ["দুধ", "গুড়া দুধ", "milk", "dudh"],
}


def _credit_and_purchases(today: date) -> dict[str, tuple[Credit, list[Purchase]]]:
    first = today.replace(day=1)
    # A purchase a few days ago, but never before the 1st of this month.
    recent = max(first, today - timedelta(days=3))

    def credit(added: int, spent: int) -> Credit:
        return Credit(D(added - spent), (CreditAddition(first, D(added)),))

    def bought(eid: str, branch: str, *amounts: int) -> list[Purchase]:
        return [Purchase(eid, recent, D(a), branch) for a in amounts]

    return {
        "E1": (credit(2000, 0), []),  # never spent -> NEVER_SPENT
        "E2": (credit(2000, 200), bought("E2", "HAMIM", 200)),  # lottery gap 300 -> CAMPAIGN_GAP
        "E3": (credit(400, 200), bought("E3", "HAMIM", 200)),  # only 200 left -> CREDIT_REMINDER
        "E4": (credit(3000, 600), bought("E4", "RUPSHI", 350, 250)),  # no campaign -> CREDIT_REMINDER
        "E5": (credit(1500, 1500), bought("E5", "HAMIM", 1500)),  # zero credit -> never dialled
        "E6": (credit(2000, 100), bought("E6", "RUPSHI", 100)),  # do-not-call (set in Callia's DB)
        "E7": (credit(2000, 1700), bought("E7", "RUPSHI", 1700)),  # 85% spent -> skipped by auto
        "E8": (credit(1000, 0), []),  # bad number
    }


class SampleRoshodSource:
    knows_purchases = True

    def __init__(self, phone_overrides: str = "", today: date | None = None) -> None:
        self._today = today
        overrides: dict[str, str] = {}
        for part in phone_overrides.split(","):
            if "=" in part:
                key, value = part.split("=", 1)
                overrides[key.strip()] = value.strip()
        self._employees = {
            eid: Employee(eid, name, hon, normalize_bd_mobile(overrides.get(eid, phone)), branch)
            for eid, name, hon, phone, branch in _EMPLOYEES
        }
        self.offline = False  # tests set this to simulate an outage

    def _check(self) -> None:
        if self.offline:
            from .base import RoshodUnavailable

            raise RoshodUnavailable("sample source set offline")

    @property
    def today(self) -> date:
        return self._today or today_dhaka()

    async def ping(self) -> bool:
        return not self.offline

    async def list_branches(self) -> list[Branch]:
        self._check()
        return list(BRANCHES)

    async def list_employees(self, branch_id=None, search=None, page=1, page_size=50, spent_pct=None) -> Page[Employee]:
        # spent_pct is ignored for the sample data.
        self._check()
        rows = [e for e in self._employees.values() if not branch_id or e.branch_id == branch_id]
        if search:
            s = search.strip().lower()
            rows = [e for e in rows if s in e.name.lower() or s in e.id.lower() or (e.phone and s in e.phone)]
        start = (page - 1) * page_size
        return Page(rows[start : start + page_size], len(rows), page, page_size)

    async def get_employee(self, employee_id: str) -> Employee | None:
        self._check()
        return self._employees.get(employee_id)

    async def get_credit(self, employee_id: str) -> Credit:
        self._check()
        data = _credit_and_purchases(self.today).get(employee_id)
        return data[0] if data else Credit(D(0))

    async def get_purchases(self, employee_id, since, until) -> list[Purchase]:
        self._check()
        data = _credit_and_purchases(self.today).get(employee_id)
        rows = data[1] if data else []
        return [p for p in rows if (since is None or p.date >= since) and (until is None or p.date <= until)]

    async def catalog(self, branch_id: str) -> list[BranchPrice]:
        return (await self.list_prices(branch_id, None, 1, 100000)).items

    def prefetch(self, branch_id: str) -> None:
        pass

    async def list_prices(self, branch_id, search=None, page=1, page_size=50, in_stock=False) -> Page[BranchPrice]:
        self._check()
        rows = []
        for pid, name_bn, name_en, pack, mrp, branches in _PRODUCTS:
            if branch_id in branches:
                price, available = branches[branch_id]
                rows.append(BranchPrice(branch_id, pid, name_bn, name_en, pack, D(mrp), D(price), available))
        if search:
            s = search.strip().lower()
            rows = [r for r in rows if s in r.name_bn.lower() or s in r.name_en.lower() or s in r.product_id.lower()]
        if in_stock:
            rows = [r for r in rows if r.available]
        start = (page - 1) * page_size
        return Page(rows[start : start + page_size], len(rows), page, page_size)
