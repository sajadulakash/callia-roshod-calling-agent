"""The one interface to Roshod's data (read-only). Two versions: sample.py and live.py."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Generic, Protocol, TypeVar

T = TypeVar("T")


class RoshodUnavailable(Exception):
    """Roshod's database did not answer. No new calls start while this happens."""


@dataclass(frozen=True)
class Branch:
    id: str
    name: str
    company: str
    code: str = ""  # shop code in the POS, e.g. SH-004 (used by credit lists)


@dataclass(frozen=True)
class Employee:
    id: str
    name: str
    honorific: str  # ভাই or আপা
    phone: str | None  # +8801XXXXXXXXX, or None when the stored number is not a valid BD mobile
    branch_id: str
    active: bool = True


@dataclass(frozen=True)
class CreditAddition:
    date: date
    amount: Decimal


@dataclass(frozen=True)
class Credit:
    balance: Decimal
    additions: tuple[CreditAddition, ...] = ()


@dataclass(frozen=True)
class Purchase:
    employee_id: str
    date: date
    amount: Decimal
    branch_id: str | None = None
    # Exact time, if Roshod stores one. With a date only, spending is counted from the next day.
    at: datetime | None = None
    # True for a month's total (credit lists): counts for "spend X in total" offers, never as one purchase.
    total: bool = False


@dataclass(frozen=True)
class BranchPrice:
    """One product's price today at one branch.

    mrp is the listed MRP (product master). roshod_price is the single price to quote:
    the branch's pricelist price, or the lowest pack (lot) MRP in stock when no list has it.
    """

    branch_id: str
    product_id: str
    name_bn: str
    name_en: str
    pack_size: str
    mrp: Decimal
    roshod_price: Decimal
    available: bool
    product_code: str = ""
    price_source: str = "pricelist"  # "pricelist" or "lot_mrp"
    above_mrp: bool = False  # pricelist price above the listed MRP: never call it a discount
    min_lot_mrp: Decimal | None = None
    max_lot_mrp: Decimal | None = None
    qty_available: Decimal | None = None
    offer_name: str = ""
    offer_ends: date | None = None

    @property
    def has_discount(self) -> bool:
        return self.price_source == "pricelist" and not self.above_mrp and self.mrp > self.roshod_price

    @property
    def saving(self) -> Decimal:
        return self.mrp - self.roshod_price if self.has_discount else Decimal(0)

    @property
    def discount_pct(self) -> Decimal | None:
        if not self.has_discount or self.mrp <= 0:
            return None
        return ((1 - self.roshod_price / self.mrp) * 100).quantize(Decimal("0.1"))

    @property
    def price_range(self) -> tuple[Decimal, Decimal] | None:
        """(lowest, highest) pack MRP when there is no list and packs in stock differ."""
        if self.price_source == "lot_mrp" and self.min_lot_mrp is not None and self.max_lot_mrp is not None \
                and self.min_lot_mrp != self.max_lot_mrp:
            return self.min_lot_mrp, self.max_lot_mrp
        return None

    @property
    def display_bn(self) -> str:
        return f"{self.name_bn} {self.pack_size}".strip()


@dataclass
class Page(Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    page_size: int = 50
    extra: dict = field(default_factory=dict)


class RoshodSource(Protocol):
    # False when spending is not known (uploaded credit lists): no "credit left", no spending pitches.
    knows_purchases: bool
    async def ping(self) -> bool: ...
    async def list_branches(self) -> list[Branch]: ...
    async def list_employees(
        self, branch_id: str | None = None, search: str | None = None, page: int = 1, page_size: int = 50,
        spent_pct: tuple[float | None, float | None] | None = None,
    ) -> Page[Employee]: ...
    # spent_pct: (from, to) share of this month's credit already spent, in %; either end may be None.
    async def get_employee(self, employee_id: str) -> Employee | None: ...
    async def get_credit(self, employee_id: str) -> Credit: ...
    async def get_purchases(self, employee_id: str, since: date | None, until: date | None) -> list[Purchase]: ...
    async def list_prices(
        self, branch_id: str, search: str | None = None, page: int = 1, page_size: int = 50, in_stock: bool = False
    ) -> Page[BranchPrice]: ...
    async def catalog(self, branch_id: str) -> list[BranchPrice]: ...
    def prefetch(self, branch_id: str) -> None: ...
