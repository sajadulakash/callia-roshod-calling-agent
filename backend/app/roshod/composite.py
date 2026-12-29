"""People from one source (sample now, Roshod's employee data later); branches and prices
from the Chainlink POS database."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from .base import Branch, BranchPrice, Credit, Employee, Page, RoshodSource
from .chainlink import ChainlinkPrices

# Sample employees are placed in two real Roshod shops, so their calls use real prices.
SAMPLE_BRANCH_TO_SHOP = {
    "HAMIM": "01M0H3XWSN44R5T32A5BECZZPR",  # SH-007 ROSHOD-CCL (Ha-Meem: Creative Collections Ltd.)
    "RUPSHI": "01M0H40BACKRWHND72VY5Z1Z7S",  # SH-008 ROSHOD-RUPSHI (Rupshi Showroom)
}


def search_prices(items: list[BranchPrice], search: str | None, in_stock: bool) -> list[BranchPrice]:
    rows = [p for p in items if p.available] if in_stock else list(items)
    if search:
        words = search.strip().lower().split()
        rows = [p for p in rows if all(w in f"{p.name_en} {p.product_code}".lower() for w in words)]
    return rows


class CompositeSource:
    def __init__(self, people: RoshodSource, prices: ChainlinkPrices, branch_map: dict[str, str] | None = None):
        self.people = people
        self.knows_purchases = getattr(people, "knows_purchases", True)
        self.prices = prices
        self.branch_map = branch_map or {}

    def _shop(self, branch_id: str | None) -> str | None:
        return self.branch_map.get(branch_id, branch_id) if branch_id else branch_id

    def _employee(self, e: Employee | None) -> Employee | None:
        return replace(e, branch_id=self._shop(e.branch_id)) if e else None

    async def ping(self) -> bool:
        return await self.people.ping() and await self.prices.ping()

    async def list_branches(self) -> list[Branch]:
        return await self.prices.list_branches()

    async def list_employees(self, branch_id=None, search=None, page=1, page_size=50, spent_pct=None) -> Page[Employee]:
        if branch_id and self.branch_map:
            # Ask the people source with its own branch id.
            back = {v: k for k, v in self.branch_map.items()}
            if branch_id not in back:
                return Page([], 0, page, page_size)
            branch_id = back[branch_id]
        result = await self.people.list_employees(branch_id, search, page, page_size, spent_pct=spent_pct)
        result.items = [self._employee(e) for e in result.items]
        return result

    async def get_employee(self, employee_id: str) -> Employee | None:
        return self._employee(await self.people.get_employee(employee_id))

    async def get_credit(self, employee_id: str) -> Credit:
        return await self.people.get_credit(employee_id)

    async def get_purchases(self, employee_id: str, since: date | None, until: date | None):
        rows = await self.people.get_purchases(employee_id, since, until)
        return [replace(p, branch_id=self._shop(p.branch_id)) for p in rows]

    async def details(self, employee_id: str) -> dict | None:
        fn = getattr(self.people, "details", None)
        return await fn(employee_id) if fn else None

    async def spending_known(self, employee_id: str) -> bool:
        fn = getattr(self.people, "spending_known", None)
        return await fn(employee_id) if fn else self.knows_purchases

    async def used_pct_3m(self, employee_id: str) -> float | None:
        fn = getattr(self.people, "used_pct_3m", None)
        return await fn(employee_id) if fn else None

    async def buyer_type(self, employee_id: str) -> str | None:
        fn = getattr(self.people, "buyer_type", None)
        return await fn(employee_id) if fn else None

    async def set_fields(self, employee_id: str, values: dict) -> bool:
        fn = getattr(self.people, "set_fields", None)
        return await fn(employee_id, values) if fn else False

    async def catalog(self, branch_id: str) -> list[BranchPrice]:
        return await self.prices.catalog(branch_id)

    def prefetch(self, branch_id: str) -> None:
        self.prices.prefetch(branch_id)

    async def list_prices(self, branch_id, search=None, page=1, page_size=50, in_stock=False) -> Page[BranchPrice]:
        rows = search_prices(await self.prices.catalog(branch_id), search, in_stock)
        start = (page - 1) * page_size
        return Page(rows[start : start + page_size], len(rows), page, page_size)
