"""Helpers shared by the dashboard API routes."""

from __future__ import annotations

import time

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import StaffUser
from ..roshod import get_source
from ..roshod.base import Branch, RoshodUnavailable

_branches: tuple[float, int, list[Branch]] | None = None


async def branches() -> list[Branch]:
    """Branch list, cached for a minute (per data source)."""
    global _branches
    source = get_source()
    if _branches and _branches[1] == id(source) and time.monotonic() - _branches[0] < 60:
        return _branches[2]
    try:
        rows = await source.list_branches()
    except RoshodUnavailable:
        if _branches and _branches[1] == id(source):
            return _branches[2]
        raise HTTPException(503, {"code": "DATA_UNAVAILABLE", "message": "Roshod data could not be loaded."})
    _branches = (time.monotonic(), id(source), rows)
    return rows


async def branch_names() -> dict[str, str]:
    try:
        return {b.id: b.name for b in await branches()}
    except HTTPException:
        return {}


async def staff_names(session: AsyncSession) -> dict[int, str]:
    rows = await session.execute(select(StaffUser.id, StaffUser.full_name))
    return {i: n for i, n in rows}


def error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def page_args(page: int, page_size: int) -> tuple[int, int]:
    return max(1, page), min(max(1, page_size), 200)


def unavailable() -> HTTPException:
    return error(503, "DATA_UNAVAILABLE", "Roshod data could not be loaded. Try again shortly.")
