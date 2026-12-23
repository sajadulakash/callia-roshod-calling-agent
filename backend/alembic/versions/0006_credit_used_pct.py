"""Average share of credit used per month over the last three months (from the POS sync).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE credit_employees ADD COLUMN used_pct_3m NUMERIC(6,1)")


def downgrade() -> None:
    op.execute("ALTER TABLE credit_employees DROP COLUMN used_pct_3m")
