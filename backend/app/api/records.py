"""Records: listen to answered calls and leave feedback for improving Callia's script."""

from __future__ import annotations

import uuid
from datetime import date
from io import BytesIO

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import REVIEW_RATINGS, REVIEW_TAGS, Call, CallRecording, CallReview, StaffUser
from ..schemas import call_out
from ..security import current_user
from ..services.recordings import file_for
from ..timeutil import DHAKA, now_utc
from .calls import OUTCOME_LABELS, _day_bounds
from .common import branch_names, error, page_args, staff_names

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])

RATING_LABELS = {"good": "Good", "needs_fix": "Needs fixing", "bad": "Bad"}
TAG_LABELS = {"rude": "Rude", "repeated": "Repeated itself", "wrong_price": "Wrong price",
              "misunderstood": "Misunderstood", "no_campaign": "No campaign", "too_long": "Too long",
              "too_fast": "Too fast", "other": "Other"}
REVIEW_FILTERS = ("unreviewed", "reviewed", *REVIEW_RATINGS)


class LineFlag(BaseModel):
    line: int = Field(ge=0)
    note: str = Field(default="", max_length=1000)


class ReviewIn(BaseModel):
    rating: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=len(REVIEW_TAGS))
    notes: str | None = Field(default=None, max_length=5000)
    line_flags: list[LineFlag] = Field(default_factory=list, max_length=200)


def _review_out(r: CallReview | None, staff: dict[int, str] | None = None) -> dict | None:
    if r is None:
        return None
    return {
        "rating": r.rating, "tags": list(r.tags or []), "notes": r.notes or "",
        "line_flags": r.line_flags or [], "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
        "reviewed_by_name": (staff or {}).get(r.reviewed_by) if r.reviewed_by else None,
    }


def _recording_out(rec: CallRecording | None) -> dict:
    if rec is None:
        return {"status": "pending"}
    status = rec.status if rec.status != "saved" or file_for(rec) else "missing"
    return {"status": status, "size_bytes": rec.size_bytes if status == "saved" else None}


def _records_query(branch_id, search, review, from_, to):
    stmt = (
        select(Call, CallRecording, CallReview)
        .outerjoin(CallRecording, CallRecording.call_id == Call.id)
        .outerjoin(CallReview, CallReview.call_id == Call.id)
        .where(Call.answered_at.is_not(None), Call.transcript.is_not(None))
    )
    if branch_id:
        stmt = stmt.where(Call.branch_id == branch_id)
    if search:
        like = f"%{search.strip()}%"
        stmt = stmt.where(or_(Call.employee_name.ilike(like), Call.employee_id.ilike(like),
                              Call.summary_bn.ilike(like), CallReview.notes.ilike(like)))
    if review == "unreviewed":
        stmt = stmt.where(CallReview.call_id.is_(None))
    elif review == "reviewed":
        stmt = stmt.where(CallReview.call_id.is_not(None))
    elif review in REVIEW_RATINGS:
        stmt = stmt.where(CallReview.rating == review)
    if from_:
        stmt = stmt.where(Call.queued_at >= _day_bounds(from_))
    if to:
        stmt = stmt.where(Call.queued_at < _day_bounds(to, end=True))
    return stmt


async def _call(session: AsyncSession, call_id: str) -> Call:
    try:
        cid = uuid.UUID(call_id)
    except ValueError:
        raise error(404, "NOT_FOUND", "No such call.")
    call = await session.get(Call, cid)
    if call is None or call.answered_at is None:
        raise error(404, "NOT_FOUND", "No such call.")
    return call


@router.get("/records")
async def records(
    branch_id: str | None = None,
    search: str | None = None,
    review: str | None = None,
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = None,
    page: int = 1,
    page_size: int = 25,
    session: AsyncSession = Depends(get_session),
):
    page, page_size = page_args(page, page_size)
    stmt = _records_query(branch_id, search, review, from_, to)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = (await session.execute(
        stmt.order_by(Call.queued_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    names = await branch_names()
    items = []
    for call, rec, rev in rows:
        out = call_out(call, names)
        out["recording"] = _recording_out(rec)
        out["review"] = _review_out(rev)
        items.append(out)
    return {"items": items, "total": total or 0, "page": page, "page_size": page_size}


EXPORT_LIMIT = 20000


@router.get("/records/export")
async def export_reviews(
    branch_id: str | None = None,
    search: str | None = None,
    review: str | None = None,
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = None,
    session: AsyncSession = Depends(get_session),
):
    """Reviewed calls (same filters as the list) and every flagged Callia line, as Excel."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    if review in (None, "", "unreviewed"):
        review = "reviewed"
    stmt = _records_query(branch_id, search, review, from_, to)
    rows = (await session.execute(stmt.order_by(Call.queued_at.desc()).limit(EXPORT_LIMIT))).all()
    names = await branch_names()

    wb = Workbook()
    calls_ws = wb.active
    calls_ws.title = "Reviews"
    calls_ws.append(["Date", "Time", "Employee", "Branch", "Outcome", "Rating", "Tags", "Notes",
                     "Flagged lines", "Summary", "Call ID"])
    lines_ws = wb.create_sheet("Flagged lines")
    lines_ws.append(["Date", "Employee", "Rating", "Line", "Callia said", "Feedback", "Call ID"])
    for ws in (calls_ws, lines_ws):
        for cell in ws[1]:
            cell.font = Font(bold=True)
        ws.freeze_panes = "A2"

    for call, _rec, rev in rows:
        when = (call.dialled_at or call.queued_at).astimezone(DHAKA)
        rating = RATING_LABELS.get(rev.rating, "") if rev else ""
        flags = (rev.line_flags or []) if rev else []
        calls_ws.append([
            when.date(), when.strftime("%H:%M"), call.employee_name, names.get(call.branch_id, call.branch_id),
            OUTCOME_LABELS.get(call.outcome, call.outcome or ""), rating,
            ", ".join(TAG_LABELS.get(t, t) for t in (rev.tags or [])) if rev else "",
            (rev.notes or "") if rev else "", len(flags), call.summary_bn or "", str(call.id),
        ])
        transcript = call.transcript or []
        for f in flags:
            i = f.get("line")
            said = transcript[i].get("message", "") if isinstance(i, int) and 0 <= i < len(transcript) else ""
            lines_ws.append([when.date(), call.employee_name, rating, (i or 0) + 1, said, f.get("note", ""), str(call.id)])

    for ws, widths in ((calls_ws, (12, 7, 22, 26, 16, 13, 30, 50, 8, 70, 38)),
                       (lines_ws, (12, 22, 13, 6, 70, 50, 38))):
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        for row in ws.iter_rows(min_row=2):
            row[0].number_format = "yyyy-mm-dd"
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"call-reviews-{from_ or 'all'}-to-{to or now_utc().astimezone(DHAKA).date()}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/records/{call_id}")
async def record_detail(call_id: str, session: AsyncSession = Depends(get_session)):
    call = await _call(session, call_id)
    staff = await staff_names(session)
    out = call_out(call, await branch_names(), staff)
    out["transcript"] = call.transcript or []
    out["recording"] = _recording_out(await session.get(CallRecording, call.id))
    out["review"] = _review_out(await session.get(CallReview, call.id), staff)
    return out


@router.get("/records/{call_id}/audio")
async def record_audio(call_id: str, session: AsyncSession = Depends(get_session)):
    call = await _call(session, call_id)
    rec = await session.get(CallRecording, call.id)
    path = file_for(rec) if rec else None
    if path is None:
        raise error(404, "NO_RECORDING", "This call has no recording.")
    return FileResponse(path, media_type=rec.content_type or "audio/mpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


@router.put("/records/{call_id}/review")
async def save_review(call_id: str, body: ReviewIn, user: StaffUser = Depends(current_user),
                      session: AsyncSession = Depends(get_session)):
    call = await _call(session, call_id)
    if body.rating is not None and body.rating not in REVIEW_RATINGS:
        raise error(400, "BAD_RATING", "Rating must be Good, Needs fixing or Bad.")
    bad_tags = [t for t in body.tags if t not in REVIEW_TAGS]
    if bad_tags:
        raise error(400, "BAD_TAG", f"Unknown tag: {bad_tags[0]}")
    n_lines = len(call.transcript or [])
    flags: dict[int, str] = {}
    for f in body.line_flags:
        if f.line >= n_lines:
            raise error(400, "BAD_LINE", "That line is not in the transcript.")
        flags[f.line] = f.note.strip()
    values = {
        "rating": body.rating,
        "tags": list(dict.fromkeys(body.tags)),
        "notes": (body.notes or "").strip() or None,
        "line_flags": [{"line": i, "note": flags[i]} for i in sorted(flags)],
        "reviewed_by": user.id,
        "reviewed_at": now_utc(),
    }
    stmt = insert(CallReview).values(call_id=call.id, **values)
    stmt = stmt.on_conflict_do_update(index_elements=[CallReview.call_id], set_=values)
    await session.execute(stmt)
    await session.commit()
    return _review_out(await session.get(CallReview, call.id, populate_existing=True), await staff_names(session))


@router.delete("/records/{call_id}/review")
async def clear_review(call_id: str, session: AsyncSession = Depends(get_session)):
    call = await _call(session, call_id)
    rev = await session.get(CallReview, call.id)
    if rev is not None:
        await session.delete(rev)
        await session.commit()
    return {"ok": True}
