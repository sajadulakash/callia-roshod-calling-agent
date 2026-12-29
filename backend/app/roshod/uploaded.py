"""Employees and their credit from the credit lists the admin uploads (this month only).

A list gives the credit for this month. How much was spent (spent_amount) is optional: it can
come from the list, be typed in on the dashboard, or (later) come from the POS. Without it Callia
talks about "this month's credit", never "credit left". With it, credit left = credit - spent,
and the spent amount counts toward "spend X in total" offers running now.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select

from ..db import sessionmaker
from ..models import CreditEmployee
from ..timeutil import month_start, now_utc, today_dhaka
from .base import Branch, Credit, CreditAddition, Employee, Page, Purchase


def _honorific(gender: str | None) -> str:
    return "আপা" if (gender or "").strip().lower() in ("female", "f", "মহিলা") else "ভাই"


def _employee(r: CreditEmployee) -> Employee:
    return Employee(r.id, r.name, _honorific(r.gender), r.phone, r.branch_id, True)


class UploadedEmployees:
    knows_purchases = False  # not for everyone: see spending_known()

    def _current(self):
        from ..services.credit_lists import month_cutoff

        today = today_dhaka()
        return [
            CreditEmployee.updated_at >= month_cutoff(now_utc()),
            or_(CreditEmployee.expires_on.is_(None), CreditEmployee.expires_on >= today),
        ]

    async def ping(self) -> bool:
        return True

    async def list_branches(self) -> list[Branch]:
        return []

    async def list_employees(self, branch_id=None, search=None, page=1, page_size=50, spent_pct=None) -> Page[Employee]:
        where = self._current()
        if branch_id:
            where.append(CreditEmployee.branch_id == branch_id)
        lo, hi = spent_pct or (None, None)
        if lo is not None or hi is not None:
            pct = CreditEmployee.spent_amount * 100 / CreditEmployee.credit_balance
            where += [CreditEmployee.spent_amount.is_not(None), CreditEmployee.credit_balance > 0]
            if lo is not None:
                where.append(pct >= lo)
            if hi is not None:
                where.append(pct <= hi)
        if search:
            s = f"%{search.strip()}%"
            where.append(or_(CreditEmployee.name.ilike(s), CreditEmployee.customer_id.ilike(s),
                             CreditEmployee.id.ilike(s), CreditEmployee.phone.ilike(s)))
        async with sessionmaker()() as session:
            total = await session.scalar(select(func.count()).select_from(CreditEmployee).where(*where)) or 0
            rows = await session.scalars(
                select(CreditEmployee).where(*where).order_by(CreditEmployee.branch_id, CreditEmployee.name,
                                                              CreditEmployee.id)
                .offset((page - 1) * page_size).limit(page_size)
            )
            return Page([_employee(r) for r in rows], int(total), page, page_size)

    async def _row(self, employee_id: str) -> CreditEmployee | None:
        async with sessionmaker()() as session:
            return await session.scalar(select(CreditEmployee).where(CreditEmployee.id == employee_id, *self._current()))

    async def get_employee(self, employee_id: str) -> Employee | None:
        r = await self._row(employee_id)
        return _employee(r) if r else None

    async def spending_known(self, employee_id: str) -> bool:
        r = await self._row(employee_id)
        return r is not None and r.spent_amount is not None

    async def used_pct_3m(self, employee_id: str) -> float | None:
        r = await self._row(employee_id)
        return float(r.used_pct_3m) if r and r.used_pct_3m is not None else None

    async def buyer_type(self, employee_id: str) -> str | None:
        r = await self._row(employee_id)
        return r.buyer_type if r else None

    async def get_credit(self, employee_id: str) -> Credit:
        r = await self._row(employee_id)
        if r is None:
            return Credit(Decimal(0))
        given = Decimal(r.credit_balance)
        left = given if r.spent_amount is None else max(Decimal(0), given - Decimal(r.spent_amount))
        return Credit(left, (CreditAddition(month_start(today_dhaka()), given),))

    async def get_purchases(self, employee_id: str, since: date | None, until: date | None) -> list[Purchase]:
        """The month's spent total as one entry dated today (exact purchases are not in the lists)."""
        r = await self._row(employee_id)
        if r is None or not r.spent_amount:
            return []
        today = today_dhaka()
        if (since and today < since) or (until and today > until):
            return []
        return [Purchase(r.id, today, Decimal(r.spent_amount), r.branch_id, total=True)]

    async def details(self, employee_id: str) -> dict | None:
        r = await self._row(employee_id)
        if r is None:
            return None
        return {"customer_id": r.customer_id, "store_code": r.store_code, "department": r.department,
                "unit_name": r.unit_name, "expires_on": r.expires_on.isoformat() if r.expires_on else None,
                "list_updated_at": r.updated_at.isoformat(), "credit_given": float(r.credit_balance),
                "spent_amount": float(r.spent_amount) if r.spent_amount is not None else None,
                "spent_source": r.spent_source, "buyer_type": r.buyer_type,
                "buyer_type_source": r.buyer_type_source, "used_pct_3m": float(r.used_pct_3m) if r.used_pct_3m is not None else None}

    async def set_fields(self, employee_id: str, values: dict) -> bool:
        """Admin edit: spent_amount (None = unknown) and/or buyer_type (None = not set)."""
        async with sessionmaker()() as session:
            r = await session.get(CreditEmployee, employee_id)
            if r is None:
                return False
            if "spent_amount" in values:
                r.spent_amount = values["spent_amount"]
                r.spent_source = "manual" if values["spent_amount"] is not None else None
            if "buyer_type" in values:
                r.buyer_type = values["buyer_type"]
                r.buyer_type_source = "manual" if values["buyer_type"] else None
            await session.commit()
            return True
