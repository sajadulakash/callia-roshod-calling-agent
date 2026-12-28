"""Outcomes for difficult calls: busy, rude_ended, off_topic_ended.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-28
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

OLD = "'interested','not_interested','callback_requested','do_not_call','wrong_person','dropped'"
NEW = OLD + ",'busy','rude_ended','off_topic_ended'"


def upgrade() -> None:
    op.execute("ALTER TABLE calls DROP CONSTRAINT calls_outcome_check")
    op.execute(f"ALTER TABLE calls ADD CONSTRAINT calls_outcome_check CHECK (outcome IN ({NEW}))")


def downgrade() -> None:
    op.execute("UPDATE calls SET outcome = 'not_interested' WHERE outcome IN ('busy','rude_ended','off_topic_ended')")
    op.execute("ALTER TABLE calls DROP CONSTRAINT calls_outcome_check")
    op.execute(f"ALTER TABLE calls ADD CONSTRAINT calls_outcome_check CHECK (outcome IN ({OLD}))")
