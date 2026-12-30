"""Monthly employee credit lists, uploaded by the admin as Excel (.xlsx) or CSV.

- Columns (header names, any order, case ignored): Customer ID, Name, Phone, Credit Balance,
  Store Code. Optional: Customer Gender, Address, Unit Name, Customer City, Expire Date,
  Customer Type.
- One employee = store code + customer ID. A new upload updates those employees and adds new
  ones ("merge"); "replace" first removes everyone else on that shop's list.
- Credit is valid for one month: on the 1st (Bangladesh time) every list uploaded before then
  is deleted, so the system is empty until new lists are uploaded.
- Phone numbers that are not valid Bangladeshi mobiles are kept as "no number" and never dialled.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import CreditEmployee, CreditUpload
from ..phone import normalize_bd_mobile
from ..timeutil import DHAKA, month_start, today_dhaka

MAX_ROWS = 50000

HEADERS = {
    "customer id": "customer_id",
    "customer gender": "gender",
    "gender": "gender",
    "name": "name",
    "phone": "phone",
    "address": "department",
    "unit name": "unit_name",
    "customer city": "city",
    "city": "city",
    "credit balance": "credit_balance",
    "expire date": "expires_on",
    "store code": "store_code",
    "customer type": "customer_type",
    "spent credit": "spent_amount",
    "spent": "spent_amount",
    "spent amount": "spent_amount",
    "credit spent": "spent_amount",
    "employee type": "buyer_type",
    "buyer type": "buyer_type",
}
BUYER_TYPES = ("regular", "infrequent", "never")
_TYPE_WORDS = {
    "regular": "regular", "regular buyer": "regular", "frequent": "regular",
    "infrequent": "infrequent", "infrequent buyer": "infrequent", "occasional": "infrequent", "irregular": "infrequent",
    "never": "never", "never bought": "never", "never buyer": "never", "non buyer": "never", "new": "never",
}


def buyer_type(value) -> str | None:
    """'Regular buyer' -> 'regular'. Unknown or empty -> None."""
    text = re.sub(r"[\s_-]+", " ", _cell_text(value).lower()).strip()
    return _TYPE_WORDS.get(text)
REQUIRED = ("customer_id", "name", "phone", "credit_balance", "store_code")
LABELS = {"customer_id": "Customer ID", "name": "Name", "phone": "Phone", "credit_balance": "Credit Balance",
          "store_code": "Store Code"}


class CreditListError(ValueError):
    """The file cannot be used. The message is shown to the admin."""


@dataclass
class Row:
    customer_id: str
    store_code: str
    name: str
    gender: str | None
    phone: str | None
    department: str | None
    unit_name: str | None
    city: str | None
    credit_balance: Decimal
    expires_on: date | None
    spent_amount: Decimal | None = None
    buyer_type: str | None = None


@dataclass
class Parsed:
    rows: list[Row] = field(default_factory=list)
    total: int = 0
    skipped: int = 0
    duplicate_ids: int = 0
    bad_phone: int = 0
    bad_type: int = 0


# ---------- reading files ----------
def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value).strip()


def read_table(file_name: str, data: bytes) -> list[list]:
    name = file_name.lower()
    if name.endswith(".xlsx"):
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            raise CreditListError("This Excel file cannot be opened.") from exc
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if name.endswith(".csv"):
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise CreditListError("This CSV file cannot be read.")
        return [row for row in csv.reader(io.StringIO(text))]
    raise CreditListError("Upload an .xlsx or .csv file.")


def _money(value) -> Decimal | None:
    try:
        amount = Decimal(_cell_text(value).replace(",", ""))
    except InvalidOperation:
        return None
    return amount.quantize(Decimal("0.01")) if amount.is_finite() else None


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _cell_text(value)[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _phone(value) -> str | None:
    """First valid Bangladeshi mobile in the cell (some cells hold two numbers)."""
    text = _cell_text(value)
    found = normalize_bd_mobile(text)
    if found:
        return found
    for part in re.split(r"[,/;|]|\s{2,}", text):
        found = normalize_bd_mobile(part)
        if found:
            return found
    return None


def clean_name(raw: str) -> str:
    name = re.sub(r"\s+", " ", raw or "").strip()
    if name.isupper():
        name = name.title()
    return name


_TITLES = {"md", "md.", "mohammad", "mohammed", "muhammad", "mohd", "mohd.", "mst", "mst.", "most", "most.",
           "mosa", "mosa.", "mosammat", "mossammat", "mrs", "mrs.", "mr", "mr.", "sk", "sk."}


def spoken_name(name: str) -> str:
    """'Md. Kamal Hossain' -> 'Kamal Hossain' (how people are addressed on the phone)."""
    words = name.split()
    while len(words) > 1 and words[0].lower().rstrip(",") in _TITLES:
        words = words[1:]
    return " ".join(words) or name


# Family names and suffixes people are not called by on the phone.
_FAMILY = {
    "khatun", "begum", "akter", "akhter", "aktar", "akther", "islam", "mia", "miah", "miya", "hossain", "hossen",
    "hosen", "hossan", "hosain", "ali", "rahman", "rahaman", "uddin", "haque", "hoque", "khan", "sheikh", "ahmed",
    "sarker", "sarkar", "das", "molla", "mollah", "roy", "ray", "mondol", "mondal", "barman", "pramanik", "howlader",
    "chowdhury", "talukder", "bepari", "biswas", "rani", "bala", "kumar", "chandra", "alam", "alom", "banu",
}


def short_name(name: str) -> str:
    """The one name to call someone by: 'Md. Abul Kashem' -> 'Kashem', 'Mosa. Samira Khatun' -> 'Samira',
    'Al Amin' -> 'Al Amin'."""
    words = [w.strip(".,") for w in spoken_name(name).split() if w.strip(".,")]
    while len(words) > 1 and words[-1].lower() in _FAMILY:
        words.pop()
    if not words:
        return name
    if len(words) > 1 and words[-2].lower() in ("al", "el"):
        return " ".join(words[-2:])
    return words[-1] if len(words[-1]) > 2 else spoken_name(name)  # initials: keep the usual name


def parse(file_name: str, data: bytes, store_code: str | None = None) -> Parsed:
    """Read a credit list. With `store_code` (the branch chosen on upload) every row goes to that
    branch and the file's Store Code column is not needed (ignored if present)."""
    table = [r for r in read_table(file_name, data) if any(_cell_text(c) for c in r)]
    if not table:
        raise CreditListError("The file is empty.")
    header = [HEADERS.get(_cell_text(h).lower()) for h in table[0]]
    missing = [LABELS[k] for k in REQUIRED if k not in header and not (store_code and k == "store_code")]
    if missing:
        raise CreditListError("Missing columns: " + ", ".join(missing) + ".")
    body = table[1:]
    if len(body) > MAX_ROWS:
        raise CreditListError(f"Too many rows (more than {MAX_ROWS:,}).")

    out = Parsed(total=len(body))
    by_key: dict[tuple[str, str], Row] = {}
    for raw in body:
        rec = {key: raw[i] if i < len(raw) else None for i, key in enumerate(header) if key}
        customer_id = _cell_text(rec.get("customer_id"))
        row_code = store_code or _cell_text(rec.get("store_code")).upper()
        name = clean_name(_cell_text(rec.get("name")))
        balance = _money(rec.get("credit_balance"))
        kind = _cell_text(rec.get("customer_type")).lower()
        if not customer_id or not row_code or not name or balance is None or (kind and kind != "credit"):
            out.skipped += 1
            continue
        phone = _phone(rec.get("phone"))
        spent = _money(rec.get("spent_amount")) if _cell_text(rec.get("spent_amount")) else None
        kind_text = _cell_text(rec.get("buyer_type"))
        btype = buyer_type(kind_text) if kind_text else None
        if kind_text and btype is None:
            out.bad_type += 1
        row = Row(
            customer_id=customer_id,
            store_code=row_code,
            name=name,
            gender=_cell_text(rec.get("gender")) or None,
            phone=phone,
            department=_cell_text(rec.get("department")) or None,
            unit_name=_cell_text(rec.get("unit_name")) or None,
            city=_cell_text(rec.get("city")) or None,
            credit_balance=balance,
            expires_on=_date(rec.get("expires_on")),
            spent_amount=spent if spent is not None and spent >= 0 else None,
            buyer_type=btype,
        )
        key = (row_code, customer_id)
        if key in by_key:
            out.duplicate_ids += 1  # the later row wins
        by_key[key] = row
    out.rows = list(by_key.values())
    out.bad_phone = sum(1 for r in out.rows if r.phone is None)
    return out


# ---------- saving ----------
def employee_id(store_code: str, customer_id: str) -> str:
    """'SH-004' + '900001' -> 'SH-004-900001' (used in page addresses, so URL-safe)."""
    return f"{store_code}-" + re.sub(r"[^0-9A-Za-z_.-]", "_", customer_id)


async def save(session: AsyncSession, parsed: Parsed, file_name: str, branch_by_code: dict[str, str],
               mode: str, user_id: int | None) -> CreditUpload:
    if mode not in ("merge", "replace"):
        raise CreditListError("Unknown upload mode.")
    codes = sorted({r.store_code for r in parsed.rows})
    if not codes:
        raise CreditListError("No usable rows in the file.")
    unknown = [c for c in codes if c not in branch_by_code]
    if unknown:
        raise CreditListError("Unknown store code: " + ", ".join(unknown) + ".")

    upload = CreditUpload(
        file_name=file_name[:200], store_codes=", ".join(codes), mode=mode, rows_total=parsed.total,
        rows_imported=len(parsed.rows), rows_bad_phone=parsed.bad_phone, rows_skipped=parsed.skipped,
        duplicate_ids=parsed.duplicate_ids, credit_total=sum((r.credit_balance for r in parsed.rows), Decimal(0)),
        uploaded_by=user_id,
    )
    session.add(upload)
    await session.flush()

    keep = {employee_id(r.store_code, r.customer_id) for r in parsed.rows}
    if mode == "replace":
        # Drop everyone at these shops who is not in the new file. People in the file are
        # updated below, so their hand-set spent amount and type are kept.
        await session.execute(
            delete(CreditEmployee).where(CreditEmployee.store_code.in_(codes), CreditEmployee.id.not_in(keep))
        )

    values = [
        {
            "id": employee_id(r.store_code, r.customer_id), "customer_id": r.customer_id, "store_code": r.store_code,
            "branch_id": branch_by_code[r.store_code], "name": r.name, "gender": r.gender, "phone": r.phone,
            "department": r.department, "unit_name": r.unit_name, "city": r.city,
            "credit_balance": r.credit_balance, "expires_on": r.expires_on, "upload_id": upload.id,
            "updated_at": func.now(), "spent_amount": r.spent_amount,
            "spent_source": "upload" if r.spent_amount is not None else None, "buyer_type": r.buyer_type,
            "buyer_type_source": "upload" if r.buyer_type else None,
        }
        for r in parsed.rows
    ]
    for start in range(0, len(values), 1000):
        stmt = insert(CreditEmployee).values(values[start : start + 1000])
        # An empty spent/type cell never wipes a value already set (e.g. by hand on the dashboard).
        keep_old = ("spent_amount", "spent_source", "buyer_type", "buyer_type_source")
        stmt = stmt.on_conflict_do_update(
            index_elements=[CreditEmployee.id],
            set_={c: (func.coalesce(stmt.excluded[c], getattr(CreditEmployee, c)) if c in keep_old else stmt.excluded[c])
                  for c in values[0] if c != "id"},
        )
        await session.execute(stmt)
    return upload


def month_cutoff(now: datetime) -> datetime:
    """00:00 on the 1st of this month, Bangladesh time. Lists uploaded before this are void."""
    return datetime.combine(month_start(today_dhaka(now)), datetime.min.time(), DHAKA)


async def purge_expired(session: AsyncSession, now: datetime) -> int:
    """Delete last month's lists (run on and after the 1st)."""
    result = await session.execute(delete(CreditEmployee).where(CreditEmployee.updated_at < month_cutoff(now)))
    return result.rowcount or 0


async def summary(session: AsyncSession, now: datetime) -> dict:
    cutoff = month_cutoff(now)
    per_branch = {
        b: {"employees": n, "no_number": bad, "credit_total": total}
        for b, n, bad, total in (
            await session.execute(
                select(
                    CreditEmployee.branch_id,
                    func.count(),
                    func.count().filter(CreditEmployee.phone.is_(None)),
                    func.coalesce(func.sum(CreditEmployee.credit_balance), 0),
                )
                .where(CreditEmployee.updated_at >= cutoff)
                .group_by(CreditEmployee.branch_id)
            )
        ).all()
    }
    uploads = (
        await session.scalars(
            select(CreditUpload).where(CreditUpload.uploaded_at >= cutoff).order_by(CreditUpload.uploaded_at.desc())
        )
    ).all()
    return {"per_branch": per_branch, "uploads": uploads, "valid_from": cutoff}
