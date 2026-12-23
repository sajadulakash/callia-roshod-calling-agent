"""The single admin login (from .env), signed HttpOnly session cookie, CSRF token, login rate limit."""

from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import get_session
from .models import StaffUser

SESSION_COOKIE = "callia_session"
CSRF_COOKIE = "callia_csrf"
CSRF_HEADER = "X-CSRF-Token"
SESSION_SECONDS = 12 * 3600

def password_fingerprint() -> str:
    """Changes whenever ADMIN_EMAIL or ADMIN_PASSWORD in .env changes, which ends existing sessions."""
    st = get_settings()
    msg = f"{st.admin_email.strip().lower()}\n{st.admin_password}".encode()
    return hmac.new(st.session_secret.encode(), msg, "sha256").hexdigest()[:16]


def check_admin_login(email: str, password: str) -> bool:
    st = get_settings()
    if not st.admin_password:
        return False
    ok_email = hmac.compare_digest(email.strip().lower().encode(), st.admin_email.strip().lower().encode())
    ok_password = hmac.compare_digest(password.encode(), st.admin_password.encode())
    return ok_email and ok_password


def session_valid(data: dict | None, user: StaffUser | None) -> bool:
    return bool(
        data and user is not None and user.is_active
        and user.email.lower() == get_settings().admin_email.strip().lower()
        and hmac.compare_digest(str(data.get("pw", "")), password_fingerprint())
    )


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_secret, salt="callia-session")


def start_session(response: Response, user: StaffUser) -> None:
    csrf = secrets.token_urlsafe(24)
    token = _serializer().dumps({"uid": user.id, "csrf": csrf, "pw": password_fingerprint()})
    secure = get_settings().cookie_secure
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True, secure=secure,
                        samesite="lax", path="/")
    # Readable by the dashboard's JavaScript, which echoes it in the X-CSRF-Token header.
    response.set_cookie(CSRF_COOKIE, csrf, max_age=SESSION_SECONDS, httponly=False, secure=secure,
                        samesite="lax", path="/")


def end_session(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def read_session(cookie: str | None) -> dict | None:
    if not cookie:
        return None
    try:
        return _serializer().loads(cookie, max_age=SESSION_SECONDS)
    except (BadSignature, SignatureExpired):
        return None


UNAUTHENTICATED = {"code": "NOT_LOGGED_IN", "message": "Please log in."}


async def current_user(request: Request, session: AsyncSession = Depends(get_session)) -> StaffUser:
    data = read_session(request.cookies.get(SESSION_COOKIE))
    if not data:
        raise HTTPException(401, UNAUTHENTICATED)
    user = await session.get(StaffUser, data["uid"])
    if not session_valid(data, user):
        raise HTTPException(401, UNAUTHENTICATED)
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not hmac.compare_digest(sent, str(data.get("csrf", ""))):
            raise HTTPException(403, {"code": "CSRF", "message": "Your session expired. Refresh the page."})
    request.state.user = user
    return user


class LoginLimiter:
    """At most `limit` failed logins per email+address in `window` seconds."""

    def __init__(self, limit: int = 5, window: int = 15 * 60) -> None:
        self.limit, self.window = limit, window
        self.failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        q = self.failures[key]
        cutoff = time.monotonic() - self.window
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.limit

    def fail(self, key: str) -> None:
        self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        self.failures.pop(key, None)


login_limiter = LoginLimiter()
