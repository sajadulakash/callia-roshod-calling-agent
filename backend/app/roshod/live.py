"""Roshod's real database (read-only). NOT usable until Taz shares the tables.

The real table and column names are unknown (handoff section 5), so every query
lives in QUERIES below. When access arrives, fill in the SQL so that each query
returns the column names shown, then set ROSHOD_SOURCE=live.

Rules kept here: read-only transactions, parameterised queries only, money as
Decimal, phone numbers converted to +880 form (invalid ones become None).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from ..phone import normalize_bd_mobile
from .base import Branch, BranchPrice, Credit, CreditAddition, Employee, Page, Purchase, RoshodUnavailable

# Each query must use :named parameters. Expected output columns are in the comment.
QUERIES: dict[str, str] = {
    # -> id, name, company
    "list_branches": "",
    # params: branch_id (or NULL), search (or NULL), limit, offset
    # -> id, name, honorific, phone, branch_id, active
    "list_employees": "",
    # params: branch_id, search  -> total
    "count_employees": "",
    # params: employee_id -> id, name, honorific, phone, branch_id, active
    "get_employee": "",
    # params: employee_id -> balance
    "get_balance": "",
    # params: employee_id -> date, amount
    "get_credit_additions": "",
    # params: employee_id, since (or NULL), until (or NULL) -> date, amount, branch_id, at (or NULL)
    "get_purchases": "",
    # params: branch_id, search (or NULL), limit, offset
    # -> product_id, name_bn, name_en, pack_size, mrp, roshod_price, available
    "list_prices": "",
    # params: branch_id, search -> total
    "count_prices": "",
}


class LiveRoshodSource:
    knows_purchases = True

    def __init__(self, url: str) -> None:
        if not url:
            raise RuntimeError("ROSHOD_SOURCE=live needs ROSHOD_DATABASE_URL.")
        missing = [name for name, sql in QUERIES.items() if not sql.strip()]
        if missing:
            raise RuntimeError(
                "ROSHOD_SOURCE=live, but the Roshod queries are not written yet: "
                + ", ".join(missing)
                + ". Fill them in backend/app/roshod/live.py once Taz shares the tables."
            )
        self._engine: AsyncEngine = create_async_engine(url, pool_pre_ping=True, pool_size=5)

    async def _rows(self, name: str, **params):
        try:
            async with self._engine.connect() as conn:
                if self._engine.dialect.name == "postgresql":
                    await conn.execute(text("SET TRANSACTION READ ONLY"))
                result = await conn.execute(text(QUERIES[name]), params)
                return [dict(r._mapping) for r in result]
        except Exception as exc:  # noqa: BLE001  any failure means "Roshod unavailable"
            raise RoshodUnavailable(str(exc)) from exc

    @staticmethod
    def _employee(r: dict) -> Employee:
        return Employee(
            str(r["id"]),
            str(r["name"]),
            r.get("honorific") or "ভাই",
            normalize_bd_mobile(r.get("phone")),
            str(r["branch_id"]),
            bool(r.get("active", True)),
        )

    async def ping(self) -> bool:
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:  # noqa: BLE001
            return False

    async def list_branches(self) -> list[Branch]:
        return [Branch(str(r["id"]), r["name"], r["company"]) for r in await self._rows("list_branches")]

    async def list_employees(self, branch_id=None, search=None, page=1, page_size=50, spent_pct=None) -> Page[Employee]:
        # spent_pct is not supported by the live Roshod queries (that source is not used for Roshod).
        rows = await self._rows(
            "list_employees", branch_id=branch_id, search=search, limit=page_size, offset=(page - 1) * page_size
        )
        total = (await self._rows("count_employees", branch_id=branch_id, search=search))[0]["total"]
        return Page([self._employee(r) for r in rows], int(total), page, page_size)

    async def get_employee(self, employee_id: str) -> Employee | None:
        rows = await self._rows("get_employee", employee_id=employee_id)
        return self._employee(rows[0]) if rows else None

    async def get_credit(self, employee_id: str) -> Credit:
        balance = await self._rows("get_balance", employee_id=employee_id)
        additions = await self._rows("get_credit_additions", employee_id=employee_id)
        return Credit(
            Decimal(str(balance[0]["balance"])) if balance else Decimal(0),
            tuple(CreditAddition(r["date"], Decimal(str(r["amount"]))) for r in additions),
        )

    async def get_purchases(self, employee_id: str, since: date | None, until: date | None) -> list[Purchase]:
        rows = await self._rows("get_purchases", employee_id=employee_id, since=since, until=until)
        return [
            Purchase(employee_id, r["date"], Decimal(str(r["amount"])), r.get("branch_id"), r.get("at"))
            for r in rows
        ]

    async def catalog(self, branch_id: str) -> list[BranchPrice]:
        return (await self.list_prices(branch_id, None, 1, 100000)).items

    def prefetch(self, branch_id: str) -> None:
        pass

    async def list_prices(self, branch_id, search=None, page=1, page_size=50, in_stock=False) -> Page[BranchPrice]:
        rows = await self._rows(
            "list_prices", branch_id=branch_id, search=search, limit=page_size, offset=(page - 1) * page_size
        )
        total = (await self._rows("count_prices", branch_id=branch_id, search=search))[0]["total"]
        items = [
            BranchPrice(
                branch_id,
                str(r["product_id"]),
                r["name_bn"],
                r.get("name_en") or "",
                r.get("pack_size") or "",
                Decimal(str(r["mrp"])),
                Decimal(str(r["roshod_price"])),
                bool(r["available"]),
            )
            for r in rows
        ]
        return Page(items, int(total), page, page_size)
