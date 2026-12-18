"""Settlement keys per workspace, and Viewers neither record nor answer payments.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-18

- ``uq_settlements_idempotency`` covers (workspace_id, recorded_by,
  idempotency_key): the same person may reuse a key in another workspace. The
  name stays, so the API still maps a violation of it to idempotency_key_reused.
- ``settlements_insert`` and ``settlements_update`` also require that the caller
  is not a Viewer of the current workspace (API spec permission matrix).
  ``app.member_role`` is NULL for an external participant, who is no workspace
  member, so they are not refused by it.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = """
ALTER TABLE qrza.settlements DROP CONSTRAINT uq_settlements_idempotency;
ALTER TABLE qrza.settlements ADD CONSTRAINT uq_settlements_idempotency
    UNIQUE (workspace_id, recorded_by, idempotency_key);

DROP POLICY settlements_insert ON qrza.settlements;
CREATE POLICY settlements_insert ON qrza.settlements FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND recorded_by = app.current_user_id()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
        AND app.member_role(app.current_workspace()) IS DISTINCT FROM 'viewer'
    );
DROP POLICY settlements_update ON qrza.settlements;
CREATE POLICY settlements_update ON qrza.settlements FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
        AND app.member_role(app.current_workspace()) IS DISTINCT FROM 'viewer'
    );
"""

# A key one person reused in another workspace since the upgrade would break the
# narrower constraint: keep the earliest as it is and suffix the later ones with
# their workspace (':' never appears in a key the API accepts, so no suffixed
# key can clash). Keys are server-owned and RLS is forced on the owner too, so
# the guard triggers and forced RLS are lifted for this one statement only.
DEDUPLICATE_KEYS_SQL = """
ALTER TABLE qrza.settlements NO FORCE ROW LEVEL SECURITY;
ALTER TABLE qrza.settlements DISABLE TRIGGER guard_settlement_write;
ALTER TABLE qrza.settlements DISABLE TRIGGER record_settlement;
UPDATE qrza.settlements s
    SET idempotency_key = s.idempotency_key || ':' || s.workspace_id::text
    WHERE EXISTS (
        SELECT 1 FROM qrza.settlements e
        WHERE e.recorded_by = s.recorded_by AND e.idempotency_key = s.idempotency_key
          AND (e.created_at, e.id) < (s.created_at, s.id)
    );
ALTER TABLE qrza.settlements ENABLE TRIGGER record_settlement;
ALTER TABLE qrza.settlements ENABLE TRIGGER guard_settlement_write;
ALTER TABLE qrza.settlements FORCE ROW LEVEL SECURITY;
"""

# As in 0005.
DOWNGRADE_SQL = """
DROP POLICY settlements_update ON qrza.settlements;
CREATE POLICY settlements_update ON qrza.settlements FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
    );
DROP POLICY settlements_insert ON qrza.settlements;
CREATE POLICY settlements_insert ON qrza.settlements FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND recorded_by = app.current_user_id()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
    );

ALTER TABLE qrza.settlements DROP CONSTRAINT uq_settlements_idempotency;
ALTER TABLE qrza.settlements ADD CONSTRAINT uq_settlements_idempotency
    UNIQUE (recorded_by, idempotency_key);
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(UPGRADE_SQL)


def downgrade() -> None:
    _run(DEDUPLICATE_KEYS_SQL)
    _run(DOWNGRADE_SQL)
