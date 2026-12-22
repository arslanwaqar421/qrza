"""Whether a workspace's base currency is locked, for its members to see.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-22

The base currency is fixed once the workspace has an expense (the L9 guard of
migration 0005). Settings screens need to know that before they offer the
choice, but expenses are visible only to the participants of their group, so
an Owner or Admin outside every group could not tell. ``app.workspace_currency_locked``
answers that one yes or no to the workspace's active members, and nothing else
(false for anyone who is not a member).

The home dashboard counts the caller's pending payments either way, so two
partial indexes find them by payer and by recipient within a workspace.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0042"
down_revision: str | Sequence[str] | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION_SQL = """
CREATE FUNCTION app.workspace_currency_locked(ws uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.member_role(ws) IS NOT NULL
       AND EXISTS (SELECT 1 FROM qrza.expenses e WHERE e.workspace_id = ws)
$$
"""


FN = "app.workspace_currency_locked(uuid)"

PENDING_INDEXES = {
    "ix_settlements_payer_pending": "(workspace_id, payer_user_id)",
    "ix_settlements_recipient_pending": "(workspace_id, recipient_user_id)",
}


def upgrade() -> None:
    # Same pattern as 0025: qrza_policy needs CREATE on the schema only to take
    # ownership, and grants as itself, since the migration owner does not inherit it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {FN} FROM PUBLIC")
    op.execute(f"ALTER FUNCTION {FN} OWNER TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FN} TO qrza_app")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    for name, columns in PENDING_INDEXES.items():
        op.execute(f"CREATE INDEX {name} ON qrza.settlements {columns} WHERE status = 'pending'")


def downgrade() -> None:
    for name in PENDING_INDEXES:
        op.execute(f"DROP INDEX qrza.{name}")
    op.execute(f"DROP FUNCTION {FN}")
