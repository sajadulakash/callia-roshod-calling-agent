"""Callia's own tables (PostgreSQL). Roshod's data is never stored here, only read.

The tables are created by the Alembic migration in alembic/versions; keep both in step.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

LIVE_STATUSES = ("ringing", "in_progress")
ACTIVE_STATUSES = ("queued", "ringing", "in_progress")
FINAL_STATUSES = ("completed", "no_answer", "declined", "cancelled", "ended_by_staff", "failed")

STATUS_LABELS = {
    "queued": "Queued",
    "ringing": "Ringing",
    "in_progress": "In progress",
    "completed": "Completed",
    "no_answer": "No answer",
    "declined": "Declined",
    "cancelled": "Cancelled",
    "ended_by_staff": "Ended by staff",
    "failed": "Failed",
    "scheduled": "Callback scheduled",
}

PRIORITY = {"call_now": 0, "callback": 1, "auto": 2}


class StaffUser(Base):
    __tablename__ = "staff_users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    email: Mapped[str] = mapped_column(Text, unique=True)
    full_name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CallPermission(Base):
    __tablename__ = "call_permissions"

    employee_id: Mapped[str] = mapped_column(Text, primary_key=True)
    calling_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    do_not_call: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(Text)
    changed_by: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    branch_id: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    basis: Mapped[str] = mapped_column(Text)
    threshold: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # optional for type 'other'
    discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    reward_text_bn: Mapped[str] = mapped_column(Text)
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Callback(Base):
    __tablename__ = "callbacks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    employee_id: Mapped[str] = mapped_column(Text)
    employee_name: Mapped[str | None] = mapped_column(Text)
    branch_id: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    requested_text: Mapped[str | None] = mapped_column(Text)
    source_call_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Call(Base):
    __tablename__ = "calls"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[str] = mapped_column(Text)
    employee_name: Mapped[str | None] = mapped_column(Text)
    phone_masked: Mapped[str | None] = mapped_column(Text)
    branch_id: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(SmallInteger)
    callback_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("callbacks.id"))
    status: Mapped[str] = mapped_column(Text)
    status_reason: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    pitch: Mapped[str | None] = mapped_column(Text)
    token_hash: Mapped[str | None] = mapped_column(Text)
    identity_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    conversation_id: Mapped[str | None] = mapped_column(Text, unique=True)
    call_sid: Mapped[str | None] = mapped_column(Text, unique=True)
    raw_status: Mapped[str | None] = mapped_column(Text)
    hangup_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("staff_users.id"))
    queued_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("staff_users.id"))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    dialled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_secs: Mapped[int | None] = mapped_column(Integer)
    transcript: Mapped[Any | None] = mapped_column(JSONB)
    summary_bn: Mapped[str | None] = mapped_column(Text)
    credits_used: Mapped[int | None] = mapped_column(Integer)



class CallRecording(Base):
    """The call's audio, saved under RECORDINGS_DIR. pending = not ready yet; missing = never recorded."""

    __tablename__ = "call_recordings"

    call_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


REVIEW_RATINGS = ("good", "needs_fix", "bad")
REVIEW_TAGS = ("rude", "repeated", "wrong_price", "misunderstood", "no_campaign", "too_long", "too_fast", "other")


class CallReview(Base):
    """An admin's feedback on one call: rating, tags, notes and flagged Callia lines."""

    __tablename__ = "call_reviews"

    call_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), primary_key=True)
    rating: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    notes: Mapped[str | None] = mapped_column(Text)
    line_flags: Mapped[Any] = mapped_column(JSONB, default=list)
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("staff_users.id"))
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    changed_by: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ActivityLog(Base):
    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(Text)
    old_value: Mapped[Any | None] = mapped_column(JSONB)
    new_value: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProductAlias(Base):
    __tablename__ = "product_aliases"

    product_id: Mapped[str] = mapped_column(Text, primary_key=True)
    alias: Mapped[str] = mapped_column(Text, primary_key=True)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeat"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    info: Mapped[Any | None] = mapped_column(JSONB)


class CreditUpload(Base):
    __tablename__ = "credit_uploads"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_name: Mapped[str] = mapped_column(Text)
    store_codes: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)
    rows_total: Mapped[int] = mapped_column(Integer)
    rows_imported: Mapped[int] = mapped_column(Integer)
    rows_bad_phone: Mapped[int] = mapped_column(Integer)
    rows_skipped: Mapped[int] = mapped_column(Integer)
    duplicate_ids: Mapped[int] = mapped_column(Integer)
    credit_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    uploaded_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("staff_users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CreditEmployee(Base):
    __tablename__ = "credit_employees"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    customer_id: Mapped[str] = mapped_column(Text)
    store_code: Mapped[str] = mapped_column(Text)
    branch_id: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    gender: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    department: Mapped[str | None] = mapped_column(Text)
    unit_name: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    credit_balance: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    expires_on: Mapped[date | None] = mapped_column(Date)
    upload_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("credit_uploads.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    spent_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    spent_source: Mapped[str | None] = mapped_column(Text)
    buyer_type: Mapped[str | None] = mapped_column(Text)
    buyer_type_source: Mapped[str | None] = mapped_column(Text)
    buys_3m: Mapped[int | None] = mapped_column(Integer)
    used_pct_3m: Mapped[Decimal | None] = mapped_column(Numeric(6, 1))
