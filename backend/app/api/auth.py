"""Login and logout for the single admin (email and password come from .env)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..models import StaffUser
from ..schemas import LoginIn, user_out
from ..security import check_admin_login, current_user, end_session, login_limiter, start_session
from .common import error

router = APIRouter(prefix="/api")


async def _admin_row(session: AsyncSession) -> StaffUser:
    """The database row the admin's actions are recorded against (created on first login)."""
    email = get_settings().admin_email.strip().lower()
    user = await session.scalar(select(StaffUser).where(func.lower(StaffUser.email) == email))
    if user is None:
        user = StaffUser(email=email, full_name="Admin", password_hash="(set in .env)", role="admin")
        session.add(user)
    user.role, user.is_active = "admin", True
    await session.commit()
    return user


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, response: Response, session: AsyncSession = Depends(get_session)):
    key = request.client.host if request.client else ""
    if login_limiter.blocked(key):
        raise error(429, "TOO_MANY_ATTEMPTS", "Too many failed attempts. Try again in 15 minutes.")
    if not get_settings().admin_password:
        raise error(503, "NO_ADMIN_PASSWORD", "Set ADMIN_PASSWORD in .env and restart the server.")
    if not check_admin_login(body.email, body.password):
        login_limiter.fail(key)
        raise error(401, "BAD_LOGIN", "Wrong email or password.")
    login_limiter.reset(key)
    user = await _admin_row(session)
    start_session(response, user)
    return user_out(user)


@router.post("/auth/logout")
async def logout(response: Response):
    end_session(response)
    return {"ok": True}


@router.get("/auth/me")
async def me(user: StaffUser = Depends(current_user)):
    return user_out(user)
