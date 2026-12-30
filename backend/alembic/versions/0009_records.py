"""Records: call recordings saved on disk, and admin reviews of calls.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE call_recordings (
            call_id      uuid PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE,
            status       text NOT NULL CHECK (status IN ('saved','pending','missing')),
            file_path    text,
            size_bytes   integer,
            content_type text,
            attempts     smallint NOT NULL DEFAULT 0,
            updated_at   timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE call_reviews (
            call_id     uuid PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE,
            rating      text CHECK (rating IN ('good','needs_fix','bad')),
            tags        text[] NOT NULL DEFAULT '{}',
            notes       text,
            line_flags  jsonb NOT NULL DEFAULT '[]',
            reviewed_by bigint REFERENCES staff_users(id),
            reviewed_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX call_reviews_rating ON call_reviews (rating)")


def downgrade() -> None:
    op.execute("DROP TABLE call_reviews")
    op.execute("DROP TABLE call_recordings")
