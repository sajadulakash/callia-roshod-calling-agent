"""Number of credit purchases in the last three months (from the POS sync).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-23
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE credit_employees ADD COLUMN buys_3m INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE credit_employees DROP COLUMN buys_3m")
