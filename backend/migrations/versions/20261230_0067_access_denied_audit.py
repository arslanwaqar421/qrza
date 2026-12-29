"""Let the app record a refused action (#286).

Revision ID: 0067
Revises: 0066
Create Date: 2026-12-30

A refusal rolls the request's transaction back, so the app writes
``security.access_denied`` itself in a second one. The insert policy admits it
only in the caller's own name, about the current workspace as a whole, for an
active member or guest of it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0067"
down_revision: str | Sequence[str] | None = "0066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The policy of 0041, with room for one more kind of event.
INSERT_POLICY = """
CREATE POLICY audit_events_insert ON qrza.audit_events FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND actor_user_id IS NOT DISTINCT FROM app.current_user_id()
        AND (pg_trigger_depth() > 0
             OR (action = 'oversight.read'
                 AND actor_user_id IS NOT NULL
                 AND app.oversight_on()
                 AND app.oversight_allowed()
                 AND app.has_role(ARRAY['owner', 'admin']))
             OR (action = 'payment_account.revealed'
                 AND entity_type = 'payment_account'
                 AND group_id IS NULL
                 AND actor_user_id IS NOT NULL
                 AND NOT app.has_role(ARRAY['viewer'])
                 AND EXISTS (SELECT 1 FROM qrza.payment_accounts pa
                             WHERE pa.id = entity_id AND pa.status = 'active'
                               AND pa.user_id <> app.current_user_id())){denied})
    )
"""
DENIED_CLAUSE = """
             OR (action = 'security.access_denied'
                 AND entity_type = 'workspace'
                 AND entity_id = app.current_workspace()
                 AND group_id IS NULL
                 AND actor_user_id IS NOT NULL
                 AND (app.is_member() OR app.participates_in_workspace()))"""


def _replace(denied: str) -> None:
    op.execute("DROP POLICY audit_events_insert ON qrza.audit_events")
    op.execute(INSERT_POLICY.format(denied=denied))


def upgrade() -> None:
    _replace(DENIED_CLAUSE)


def downgrade() -> None:
    _replace("")
