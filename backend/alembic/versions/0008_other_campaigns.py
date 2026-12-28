"""Campaign type 'other': free-text offer, spend amount optional.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE campaigns DROP CONSTRAINT IF EXISTS campaigns_type_check")
    op.execute("ALTER TABLE campaigns ADD CONSTRAINT campaigns_type_check CHECK (type IN ('lottery','flat_discount','other'))")
    op.execute("ALTER TABLE campaigns DROP CONSTRAINT IF EXISTS campaigns_threshold_check")
    op.execute("ALTER TABLE campaigns ALTER COLUMN threshold DROP NOT NULL")
    op.execute("ALTER TABLE campaigns ADD CONSTRAINT campaigns_threshold_check CHECK (threshold IS NULL OR threshold > 0)")
    op.execute("ALTER TABLE campaigns ADD CONSTRAINT campaigns_threshold_needed CHECK (type = 'other' OR threshold IS NOT NULL)")


def downgrade() -> None:
    op.execute("DELETE FROM campaigns WHERE type = 'other'")
    op.execute("ALTER TABLE campaigns DROP CONSTRAINT IF EXISTS campaigns_threshold_needed")
    op.execute("ALTER TABLE campaigns ALTER COLUMN threshold SET NOT NULL")
    op.execute("ALTER TABLE campaigns DROP CONSTRAINT IF EXISTS campaigns_type_check")
    op.execute("ALTER TABLE campaigns ADD CONSTRAINT campaigns_type_check CHECK (type IN ('lottery','flat_discount'))")
