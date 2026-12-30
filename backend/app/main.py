"""FastAPI app: dashboard API, agent tools, post-call webhook, health, and (if built) the dashboard."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .agent_tools.router import router as tools_router
from .api import auth, calls, credit_lists, employees, misc, records
from .api.live import hub
from .api.live import router as live_router
from .api.misc import worker_ok
from .config import ROOT_DIR, get_settings
from .db import dispose_engine, sessionmaker
from .roshod import get_source
from .webhooks.elevenlabs import router as webhook_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DIST = ROOT_DIR / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_settings().check_safe()
    await hub.start()
    yield
    await hub.stop()
    await dispose_engine()


app = FastAPI(title="Callia for Roshod", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

settings = get_settings()
if settings.frontend_origin:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    detail = exc.detail
    body = detail if isinstance(detail, dict) and "code" in detail else {"code": "ERROR", "message": str(detail)}
    return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(p) for p in first.get("loc", [])[1:]) or "input"
    return JSONResponse({"code": "INVALID", "message": f"Check {field}: {first.get('msg', 'invalid value')}"}, 422)


@app.get("/health")
async def health():
    out = {"api": True}
    try:
        async with sessionmaker()() as session:
            await session.execute(text("SELECT 1"))
            out["database"] = True
            out["worker"] = await worker_ok(session)
    except Exception:  # noqa: BLE001
        out["database"] = False
        out["worker"] = False
    try:
        out["roshod"] = await get_source().ping()
    except Exception:  # noqa: BLE001
        out["roshod"] = False
    status = 200 if out["database"] else 503
    return JSONResponse(out, status_code=status)


for r in (auth.router, calls.router, records.router, credit_lists.router, employees.router, misc.router, live_router, tools_router, webhook_router):
    app.include_router(r)


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith(("api/", "agent-tools/", "webhooks/")):
            raise HTTPException(404, {"code": "NOT_FOUND", "message": "Not found"})
        file = DIST / path
        if path and file.is_file() and DIST in file.resolve().parents:
            return FileResponse(file)
        return FileResponse(DIST / "index.html")
