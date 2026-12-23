"""Employee credit lists uploaded by the admin (one month's validity).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SQL = """
CREATE TABLE credit_uploads (
  id             BIGSERIAL PRIMARY KEY,
  file_name      TEXT NOT NULL,
  store_codes    TEXT NOT NULL,
  mode           TEXT NOT NULL CHECK (mode IN ('merge','replace')),
  rows_total     INTEGER NOT NULL,
  rows_imported  INTEGER NOT NULL,
  rows_bad_phone INTEGER NOT NULL,
  rows_skipped   INTEGER NOT NULL,
  duplicate_ids  INTEGER NOT NULL,
  credit_total   NUMERIC(14,2) NOT NULL,
  uploaded_by    BIGINT REFERENCES staff_users(id),
  uploaded_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per employee on a credit list. Everything uploaded before the 1st of the
-- current month (Bangladesh time) is deleted on the 1st.
CREATE TABLE credit_employees (
  id             TEXT PRIMARY KEY,            -- '<store code>-<customer id>'
  customer_id    TEXT NOT NULL,
  store_code     TEXT NOT NULL,
  branch_id      TEXT NOT NULL,
  name           TEXT NOT NULL,
  gender         TEXT,
  phone          TEXT,                        -- +8801XXXXXXXXX, NULL when not a valid BD mobile
  department     TEXT,
  unit_name      TEXT,
  city           TEXT,
  credit_balance NUMERIC(12,2) NOT NULL,
  expires_on     DATE,
  upload_id      BIGINT REFERENCES credit_uploads(id) ON DELETE SET NULL,
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX credit_employees_branch ON credit_employees (branch_id, name);
CREATE INDEX credit_employees_updated ON credit_employees (updated_at);
"""


def upgrade() -> None:
    # One statement at a time (asyncpg runs a single command per execute).
    for statement in (part.strip() for part in SQL.split(";")):
        if statement and not all(line.strip().startswith("--") for line in statement.splitlines() if line.strip()):
            op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS credit_employees, credit_uploads CASCADE")
