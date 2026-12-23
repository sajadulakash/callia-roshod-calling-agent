"""Spent credit and employee type on credit-list employees.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-23
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE credit_employees ADD COLUMN spent_amount NUMERIC(12,2) CHECK (spent_amount >= 0)")
    op.execute("ALTER TABLE credit_employees ADD COLUMN spent_source TEXT")  # upload | manual | pos
    op.execute(
        "ALTER TABLE credit_employees ADD COLUMN buyer_type TEXT "
        "CHECK (buyer_type IN ('regular','infrequent','never'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE credit_employees DROP COLUMN spent_amount, DROP COLUMN spent_source, DROP COLUMN buyer_type")
