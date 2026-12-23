"""Initial Callia tables (handoff section 6).

Revision ID: 0001
Revises:
Create Date: 2026-12-23
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL = """
CREATE TABLE staff_users (
  id            BIGSERIAL PRIMARY KEY,
  email         TEXT UNIQUE NOT NULL,
  full_name     TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('admin','staff')),
  is_active     BOOLEAN NOT NULL DEFAULT TRUE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE call_permissions (
  employee_id     TEXT PRIMARY KEY,
  calling_enabled BOOLEAN NOT NULL DEFAULT TRUE,
  do_not_call     BOOLEAN NOT NULL DEFAULT FALSE,
  reason          TEXT,
  changed_by      TEXT NOT NULL,
  changed_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE campaigns (
  id              BIGSERIAL PRIMARY KEY,
  name            TEXT NOT NULL,
  branch_id       TEXT NOT NULL,
  type            TEXT NOT NULL CHECK (type IN ('lottery','flat_discount')),
  basis           TEXT NOT NULL CHECK (basis IN ('per_purchase','cumulative')),
  threshold       NUMERIC(12,2) NOT NULL CHECK (threshold > 0),
  discount_amount NUMERIC(12,2),
  reward_text_bn  TEXT NOT NULL,
  starts_on       DATE NOT NULL,
  ends_on         DATE NOT NULL,
  stopped_at      TIMESTAMPTZ,
  created_by      BIGINT NOT NULL REFERENCES staff_users(id),
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (ends_on >= starts_on),
  CHECK (type <> 'flat_discount' OR discount_amount > 0)
);

CREATE TABLE callbacks (
  id             BIGSERIAL PRIMARY KEY,
  employee_id    TEXT NOT NULL,
  employee_name  TEXT,
  branch_id      TEXT NOT NULL,
  due_at         TIMESTAMPTZ NOT NULL,
  requested_text TEXT,
  source_call_id UUID,
  status         TEXT NOT NULL CHECK (status IN ('scheduled','done','cancelled')),
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_scheduled_callback
  ON callbacks (employee_id) WHERE status = 'scheduled';

CREATE TABLE calls (
  id              UUID PRIMARY KEY,
  employee_id     TEXT NOT NULL,
  employee_name   TEXT,
  phone_masked    TEXT,
  branch_id       TEXT NOT NULL,
  source          TEXT NOT NULL CHECK (source IN ('auto','callback','call_now')),
  priority        SMALLINT NOT NULL,
  callback_id     BIGINT REFERENCES callbacks(id),
  status          TEXT NOT NULL CHECK (status IN (
                    'queued','ringing','in_progress','completed','no_answer',
                    'declined','cancelled','ended_by_staff','failed')),
  status_reason   TEXT,
  outcome         TEXT CHECK (outcome IN ('interested','not_interested','callback_requested',
                                          'do_not_call','wrong_person','dropped')),
  pitch           TEXT,
  token_hash      TEXT,
  identity_ok     BOOLEAN NOT NULL DEFAULT FALSE,
  conversation_id TEXT UNIQUE,
  call_sid        TEXT UNIQUE,
  raw_status      TEXT,
  hangup_by       BIGINT REFERENCES staff_users(id),
  queued_by       BIGINT REFERENCES staff_users(id),
  queued_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  dialled_at      TIMESTAMPTZ,
  answered_at     TIMESTAMPTZ,
  ended_at        TIMESTAMPTZ,
  duration_secs   INTEGER,
  transcript      JSONB,
  summary_bn      TEXT,
  credits_used    INTEGER
);
CREATE UNIQUE INDEX one_active_call_per_employee
  ON calls (employee_id) WHERE status IN ('queued','ringing','in_progress');
CREATE INDEX calls_queue ON calls (priority, queued_at) WHERE status = 'queued';
CREATE INDEX calls_history ON calls (branch_id, queued_at DESC);
CREATE INDEX calls_employee ON calls (employee_id, queued_at DESC);
CREATE UNIQUE INDEX calls_token ON calls (token_hash) WHERE token_hash IS NOT NULL;

CREATE TABLE settings (
  key        TEXT PRIMARY KEY,
  value      JSONB NOT NULL,
  changed_by TEXT NOT NULL,
  changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE activity_log (
  id         BIGSERIAL PRIMARY KEY,
  actor      TEXT NOT NULL,
  action     TEXT NOT NULL,
  target     TEXT,
  old_value  JSONB,
  new_value  JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The activity log is add-only: edits and deletes are refused by the database itself.
CREATE FUNCTION activity_log_add_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'activity_log is add-only';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER activity_log_no_change BEFORE UPDATE OR DELETE ON activity_log
  FOR EACH ROW EXECUTE FUNCTION activity_log_add_only();

CREATE TABLE product_aliases (
  product_id TEXT NOT NULL,
  alias      TEXT NOT NULL,
  PRIMARY KEY (product_id, alias)
);

CREATE TABLE worker_heartbeat (
  id      SMALLINT PRIMARY KEY,
  beat_at TIMESTAMPTZ NOT NULL,
  info    JSONB
);
"""


def upgrade() -> None:
    for statement in _split(SQL):
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        "DROP TABLE IF EXISTS worker_heartbeat, product_aliases, activity_log, settings, calls, "
        "callbacks, campaigns, call_permissions, staff_users CASCADE"
    )
    op.execute("DROP FUNCTION IF EXISTS activity_log_add_only()")


def _split(sql: str) -> list[str]:
    """Split on ';' at line ends, keeping the $$ function body in one piece."""
    statements, current, in_body = [], [], False
    for line in sql.strip().splitlines():
        if line.strip().startswith("--") and not in_body:
            continue
        current.append(line)
        if line.count("$$") % 2 == 1:
            in_body = not in_body
        if not in_body and line.rstrip().endswith(";"):
            statements.append("\n".join(current))
            current = []
    if current and "".join(current).strip():
        statements.append("\n".join(current))
    return statements
