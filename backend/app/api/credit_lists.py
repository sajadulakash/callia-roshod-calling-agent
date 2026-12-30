"""Upload monthly employee credit lists (admin only; the dashboard has one admin)."""

from __future__ import annotations

from io import BytesIO

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import StaffUser
from ..roshod import get_source
from ..roshod.base import RoshodUnavailable
from ..security import current_user
from ..services import audit, credit_lists, events, pos_credit
from ..timeutil import now_utc
from .common import branches, error, unavailable

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])

MAX_BYTES = 25 * 1024 * 1024


def upload_out(u) -> dict:
    return {
        "id": u.id, "file_name": u.file_name, "store_codes": u.store_codes, "mode": u.mode,
        "rows_total": u.rows_total, "rows_imported": u.rows_imported, "rows_bad_phone": u.rows_bad_phone,
        "rows_skipped": u.rows_skipped, "duplicate_ids": u.duplicate_ids, "credit_total": float(u.credit_total),
        "uploaded_at": u.uploaded_at.isoformat() if u.uploaded_at else None,
    }


# No Store Code column: the branch is chosen on the upload form.
TEMPLATE_HEADERS = ["Customer ID", "Name", "Phone", "Credit Balance", "Customer Gender", "Address",
                    "Unit Name", "Customer City", "Expire Date", "Spent Credit", "Employee Type"]
TEMPLATE_REQUIRED = 4
TEMPLATE_ROWS = [
    ["100001", "Sample Name", "017XXXXXXXX", 3000, "Male", "Sewing", "Unit 1", "Dhaka", "2027-01-31", "", ""],
    ["100002", "Sample Name 2", "018XXXXXXXX", 2500, "Female", "Finishing", "Unit 2", "Dhaka", "2027-01-31",
     1200, "Regular"],
]


@router.get("/credit-lists/template")
async def template():
    """A blank credit list in the upload format: required columns first (bold), two sample rows."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Credit list"
    ws.append(TEMPLATE_HEADERS)
    for i, cell in enumerate(ws[1]):
        cell.font = Font(bold=i < TEMPLATE_REQUIRED)
    for row in TEMPLATE_ROWS:
        ws.append(row)
    for col, width in zip("ABCDEFGHIJK", (13, 22, 15, 15, 16, 14, 12, 14, 13, 13, 15)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        row[0].number_format = row[2].number_format = "@"  # keep IDs and phone numbers as text
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="credit-list-template.xlsx"'},
    )


@router.get("/credit-lists")
async def credit_list_summary(session: AsyncSession = Depends(get_session)):
    data = await credit_lists.summary(session, now_utc())
    try:
        shop_list = await branches()
    except RoshodUnavailable:
        raise unavailable()
    rows = []
    for b in shop_list:
        stats = data["per_branch"].get(b.id, {})
        rows.append({"branch_id": b.id, "branch_name": b.name, "store_code": b.code,
                     "employees": stats.get("employees", 0), "no_number": stats.get("no_number", 0),
                     "credit_total": float(stats.get("credit_total", 0))})
    return {"valid_from": data["valid_from"].isoformat(), "branches": rows,
            "uploads": [upload_out(u) for u in data["uploads"]],
            "pos_sync": await pos_credit.last_status(session),
            "pos_sync_available": pos_credit.prices_db(get_source()) is not None}


async def _sync(session: AsyncSession):
    prices = pos_credit.prices_db(get_source())
    if prices is None:
        return None
    result = await pos_credit.sync(session, prices, now_utc())
    await session.commit()
    return result


@router.post("/credit-lists/sync")
async def sync_from_pos(user: StaffUser = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """Fill spent credit and employee type from the POS now."""
    try:
        result = await _sync(session)
    except RoshodUnavailable:
        raise unavailable()
    if result is None:
        raise error(400, "NO_POS", "The POS database is not connected.")
    await events.notify(session, "employees")
    await session.commit()
    return {"matched": result.matched, "unmatched": result.unmatched, "types": result.types}


@router.post("/credit-lists/upload")
async def upload_credit_list(file: UploadFile = File(...), branch_id: str = Form(""), mode: str = Form("merge"),
                             user: StaffUser = Depends(current_user), session: AsyncSession = Depends(get_session)):
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise error(400, "FILE_TOO_LARGE", "The file is larger than 25 MB.")
    name = file.filename or "upload"
    if not branch_id:
        raise error(400, "BRANCH_REQUIRED", "Choose the branch this list is for.")
    try:
        all_branches = await branches()
        branch = next((b for b in all_branches if str(b.id) == branch_id), None)
        if branch is None or not branch.code:
            raise error(400, "BAD_BRANCH", "Unknown branch.")
        parsed = credit_lists.parse(name, data, store_code=branch.code)
        by_code = {b.code: b.id for b in all_branches if b.code}
        upload = await credit_lists.save(session, parsed, name, by_code, mode, user.id)
    except credit_lists.CreditListError as exc:
        raise error(400, "BAD_FILE", str(exc))
    except RoshodUnavailable:
        raise unavailable()
    await audit.log(session, audit.staff_actor(user), "credit_list.upload", upload.store_codes, None,
                    {"file": name, "mode": mode, "rows": upload.rows_imported})
    await events.notify(session, "employees", "status")
    await events.wake_worker(session)
    await session.commit()
    try:
        await _sync(session)  # fill spent and type for the new people straight away
    except Exception:  # noqa: BLE001  the upload itself is saved; the hourly sync retries
        await session.rollback()
    return upload_out(upload)
