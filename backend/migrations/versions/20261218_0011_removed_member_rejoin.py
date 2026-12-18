"""A removed member comes back only through an invitation made after the removal.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-18

Until now a member who was removed could rejoin at once with any invitation that
was still pending, such as the multi-use link they joined through. Now:

- ``invitation_acceptable`` refuses an invitation to someone whose membership of
  the workspace was removed at or after the invitation was created. It answers
  false, as for any other invitation that cannot be accepted, so the invitee
  learns nothing about why.
- ``invitation_accepted_now`` refuses the same, so ``guard_member_update``'s
  rejoin branch and the membership policies that call it cannot reactivate such
  a membership even if the acceptance were recorded some other way.

A member who left on their own may still rejoin with a pending invitation, as
before.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Replaced in place as qrza_policy, which owns them: grants, owner, security and
# search_path stay as 0009 set them.
REPLACED_DEFINER_SQL = """
-- The presented invitation can be accepted by the caller, in the current workspace.
CREATE OR REPLACE FUNCTION app.invitation_acceptable(inv uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.workspace_invitations i
        JOIN qrza.workspaces w ON w.id = i.workspace_id
        WHERE i.id = inv
          AND i.workspace_id = app.current_workspace()
          AND i.token_hash = app.presented_invitation_hash()
          AND i.status = 'pending'
          AND i.expires_at > now()
          AND (i.max_uses IS NULL OR i.use_count < i.max_uses)
          AND w.status = 'active' AND w.type = 'organization'
          -- Its issuer may still issue it: an active Owner, or an active Admin
          -- when it is not for an Admin.
          AND EXISTS (
              SELECT 1 FROM qrza.workspace_members m
              WHERE m.workspace_id = i.workspace_id AND m.user_id = i.created_by
                AND m.status = 'active'
                AND (m.role = 'owner' OR (m.role = 'admin' AND i.role <> 'admin'))
          )
          -- Someone removed comes back only through an invitation made after.
          AND NOT EXISTS (
              SELECT 1 FROM qrza.workspace_members r
              WHERE r.workspace_id = i.workspace_id AND r.user_id = app.current_user_id()
                AND r.status = 'removed' AND r.left_at >= i.created_at
          )
          AND (i.kind = 'link' OR EXISTS (
              SELECT 1 FROM qrza.users u
              WHERE u.id = app.current_user_id() AND u.status = 'active'
                AND u.email_verified_at IS NOT NULL
                AND u.email OPERATOR(public.=) i.email
          ))
    )
$$;

-- This transaction recorded the caller's acceptance of the presented invitation,
-- with exactly this role, kind and inviter.
CREATE OR REPLACE FUNCTION app.invitation_accepted_now(
    ws uuid, p_role text, p_via text, p_inviter uuid
)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT ws = app.current_workspace() AND EXISTS (
        SELECT 1 FROM qrza.workspace_invitations i
        WHERE i.workspace_id = ws
          AND i.token_hash = app.presented_invitation_hash()
          AND i.responded_by = app.current_user_id()
          AND i.responded_at = now()
          AND i.status IN ('pending', 'accepted', 'exhausted')
          AND i.role = p_role
          AND i.created_by = p_inviter
          AND i.kind = CASE p_via WHEN 'email_invitation' THEN 'email'
                                  WHEN 'link_invitation' THEN 'link' END
          -- Someone removed comes back only through an invitation made after.
          AND NOT EXISTS (
              SELECT 1 FROM qrza.workspace_members r
              WHERE r.workspace_id = i.workspace_id AND r.user_id = app.current_user_id()
                AND r.status = 'removed' AND r.left_at >= i.created_at
          )
    )
$$;
"""

# As in 0009, for the downgrade.
PREVIOUS_DEFINER_SQL = """
CREATE OR REPLACE FUNCTION app.invitation_acceptable(inv uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.workspace_invitations i
        JOIN qrza.workspaces w ON w.id = i.workspace_id
        WHERE i.id = inv
          AND i.workspace_id = app.current_workspace()
          AND i.token_hash = app.presented_invitation_hash()
          AND i.status = 'pending'
          AND i.expires_at > now()
          AND (i.max_uses IS NULL OR i.use_count < i.max_uses)
          AND w.status = 'active' AND w.type = 'organization'
          AND EXISTS (
              SELECT 1 FROM qrza.workspace_members m
              WHERE m.workspace_id = i.workspace_id AND m.user_id = i.created_by
                AND m.status = 'active'
                AND (m.role = 'owner' OR (m.role = 'admin' AND i.role <> 'admin'))
          )
          AND (i.kind = 'link' OR EXISTS (
              SELECT 1 FROM qrza.users u
              WHERE u.id = app.current_user_id() AND u.status = 'active'
                AND u.email_verified_at IS NOT NULL
                AND u.email OPERATOR(public.=) i.email
          ))
    )
$$;

CREATE OR REPLACE FUNCTION app.invitation_accepted_now(
    ws uuid, p_role text, p_via text, p_inviter uuid
)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT ws = app.current_workspace() AND EXISTS (
        SELECT 1 FROM qrza.workspace_invitations i
        WHERE i.workspace_id = ws
          AND i.token_hash = app.presented_invitation_hash()
          AND i.responded_by = app.current_user_id()
          AND i.responded_at = now()
          AND i.status IN ('pending', 'accepted', 'exhausted')
          AND i.role = p_role
          AND i.created_by = p_inviter
          AND i.kind = CASE p_via WHEN 'email_invitation' THEN 'email'
                                  WHEN 'link_invitation' THEN 'link' END
    )
$$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _as_policy_role(script: str) -> None:
    """Replace functions qrza_policy owns, as qrza_policy (only an owner may).

    Same pattern as 0010: qrza_policy needs CREATE on the schema only while it
    replaces them.
    """
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    _run(script)
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def upgrade() -> None:
    _as_policy_role(REPLACED_DEFINER_SQL)


def downgrade() -> None:
    _as_policy_role(PREVIOUS_DEFINER_SQL)
