"""Request bodies and response shapes for the dashboard API."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from .models import STATUS_LABELS, Call, Callback, StaffUser
from .services.money import num


class LoginIn(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool = True
    created_at: datetime | None = None


class CallNowIn(BaseModel):
    employee_id: str


class PermissionsIn(BaseModel):
    employee_ids: list[str] = Field(min_length=1, max_length=1000)
    calling_enabled: bool


class ReasonIn(BaseModel):
    reason: str = Field(min_length=2, max_length=500)


class CallbackPatch(BaseModel):
    due_at: datetime


class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    branch_id: str
    type: Literal["lottery", "flat_discount", "other"]
    basis: Literal["per_purchase", "cumulative"]
    threshold: Decimal | None = Field(default=None, gt=0)  # optional only for "other"
    discount_amount: Decimal | None = None
    reward_text_bn: str = Field(min_length=1, max_length=500)
    starts_on: date
    ends_on: date


class CampaignPatch(BaseModel):
    name: str | None = None
    type: Literal["lottery", "flat_discount", "other"] | None = None
    basis: Literal["per_purchase", "cumulative"] | None = None
    threshold: Decimal | None = Field(default=None, gt=0)
    discount_amount: Decimal | None = None
    reward_text_bn: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None


class PreviewIn(BaseModel):
    type: Literal["lottery", "flat_discount", "other"]
    basis: Literal["per_purchase", "cumulative"]
    threshold: Decimal | None = Field(default=None, gt=0)
    discount_amount: Decimal | None = None
    reward_text_bn: str = ""


def user_out(u: StaffUser) -> dict:
    return UserOut(
        id=u.id, email=u.email, full_name=u.full_name, role=u.role, is_active=u.is_active, created_at=u.created_at
    ).model_dump(mode="json")


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def call_out(c: Call, branch_names: dict[str, str] | None = None, staff_names: dict[int, str] | None = None) -> dict:
    return {
        "id": str(c.id),
        "employee_id": c.employee_id,
        "employee_name": c.employee_name,
        "phone_masked": c.phone_masked,
        "branch_id": c.branch_id,
        "branch_name": (branch_names or {}).get(c.branch_id, c.branch_id),
        "source": c.source,
        "status": c.status,
        "status_label": STATUS_LABELS.get(c.status, c.status),
        "status_reason": c.status_reason,
        "outcome": c.outcome,
        "pitch": c.pitch,
        "queued_at": iso(c.queued_at),
        "dialled_at": iso(c.dialled_at),
        "answered_at": iso(c.answered_at),
        "ended_at": iso(c.ended_at),
        "duration_secs": c.duration_secs,
        "summary_bn": c.summary_bn,
        "credits_used": c.credits_used,
        "hangup_by_name": (staff_names or {}).get(c.hangup_by) if c.hangup_by else None,
    }


def callback_out(cb: Callback, branch_names: dict[str, str] | None = None) -> dict:
    return {
        "id": cb.id,
        "employee_id": cb.employee_id,
        "employee_name": cb.employee_name,
        "branch_id": cb.branch_id,
        "branch_name": (branch_names or {}).get(cb.branch_id, cb.branch_id),
        "due_at": iso(cb.due_at),
        "requested_text": cb.requested_text,
        "status": cb.status,
        "status_label": STATUS_LABELS.get(cb.status, cb.status),
        "created_at": iso(cb.created_at),
    }


def money(value: Any) -> float | int:
    return num(value)
