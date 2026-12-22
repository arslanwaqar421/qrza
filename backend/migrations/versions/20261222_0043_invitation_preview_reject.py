"""Workspace invitation preview, and declining an email invitation.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-22

``app.workspace_invitation_preview`` (SECURITY DEFINER, read-only) answers, to
anyone holding a token and before they sign in, the workspace's name, the
inviter's display name, the role, the kind and the expiry of an invitation that
can still be used: pending, unexpired, not used up, in an active organization
workspace, from an issuer who may still issue it. Nothing about members, and
nothing at all for any other token.

``guard_invitation_write`` (0011) gains one change an invitee may make: declining
an email invitation addressed to their own verified email, while it could still
be accepted (``app.invitation_acceptable``). It sets the status to 'rejected',
counts no use and stamps the caller and now(); the audit trigger (0040) records
it. A rejected invitation can no longer be accepted. Link invitations are shared,
so they are never declined for everyone.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0043"
down_revision: str | Sequence[str] | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PREVIEW_FN = "app.workspace_invitation_preview(bytea)"

PREVIEW_SQL = """
CREATE FUNCTION app.workspace_invitation_preview(p_token_hash bytea)
RETURNS TABLE (workspace_name text, inviter_name text, role text, kind text,
               expires_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT w.name, u.display_name, i.role, i.kind, i.expires_at
    FROM qrza.workspace_invitations i
    JOIN qrza.workspaces w ON w.id = i.workspace_id
    JOIN qrza.users u ON u.id = i.created_by
    WHERE octet_length(p_token_hash) = 32
      AND i.token_hash = p_token_hash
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
$$
"""

GUARD_INVITATION_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_invitation_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean := app.has_role(ARRAY['owner', 'admin']);
    ws_type text;
    ws_status text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.workspace_id IS DISTINCT FROM app.current_workspace() OR NOT manager THEN
            RAISE EXCEPTION 'not allowed to invite to this workspace'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        -- An Admin cannot make Admins, by invitation or otherwise.
        IF NEW.role = 'admin' AND NOT app.has_role(ARRAY['owner']) THEN
            RAISE EXCEPTION 'only the owner can invite an admin'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        SELECT w.type, w.status INTO ws_type, ws_status
        FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
        IF ws_status IS DISTINCT FROM 'active' THEN
            RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
        END IF;
        IF ws_type IS DISTINCT FROM 'organization' THEN
            RAISE EXCEPTION 'a personal workspace has no other members'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.expires_at <= now() OR NEW.expires_at > now() + interval '30 days' THEN
            RAISE EXCEPTION 'an invitation must expire within 30 days'
                USING ERRCODE = 'check_violation';
        END IF;
        -- Server-owned.
        NEW.created_by := app.current_user_id();
        NEW.created_at := now();
        NEW.use_count := 0;
        NEW.status := 'pending';
        NEW.responded_by := NULL;
        NEW.responded_at := NULL;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.workspace_id, NEW.kind, NEW.email, NEW.token_hash, NEW.role, NEW.max_uses,
        NEW.expires_at, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.kind, OLD.email, OLD.token_hash, OLD.role, OLD.max_uses,
        OLD.expires_at, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'an invitation cannot be rewritten'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'pending' AND NEW.status = 'revoked'
       AND (NEW.use_count, NEW.responded_by, NEW.responded_at)
           IS NOT DISTINCT FROM (OLD.use_count, OLD.responded_by, OLD.responded_at) THEN
        IF manager THEN
            -- By hand, only the Owner revokes an Admin invitation. The database's
            -- own revocations, from triggers on workspace_members (depth 2 and
            -- more), may revoke any: the app has no TRIGGER privilege, so no
            -- statement of its own runs that deep.
            IF OLD.role = 'admin' AND NOT app.has_role(ARRAY['owner'])
               AND pg_trigger_depth() < 2 THEN
                RAISE EXCEPTION 'only the owner can revoke an admin invitation'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NOT app.workspace_is_writable(OLD.workspace_id) THEN
                RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END IF;
    END IF;
    -- The invitee declining an email invitation addressed to them: it counts no
    -- use, and stamps the caller and now(). A link is shared, so nobody declines
    -- it for everyone.
    IF NEW.status = 'rejected' AND OLD.kind = 'email' THEN
        IF NOT app.invitation_acceptable(OLD.id) THEN
            RAISE EXCEPTION 'not allowed to change this invitation'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        NEW.use_count := OLD.use_count;
        NEW.responded_by := app.current_user_id();
        NEW.responded_at := now();
        RETURN NEW;
    END IF;
    -- Otherwise the one change is the invitee accepting: whatever was sent, it
    -- counts one use by the caller, now.
    IF NOT app.invitation_acceptable(OLD.id) THEN
        RAISE EXCEPTION 'not allowed to change this invitation'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.use_count := OLD.use_count + 1;
    NEW.responded_by := app.current_user_id();
    NEW.responded_at := now();
    NEW.status := CASE
        WHEN OLD.kind = 'email' THEN 'accepted'
        WHEN OLD.max_uses IS NOT NULL AND OLD.use_count + 1 >= OLD.max_uses THEN 'exhausted'
        ELSE 'pending'
    END;
    RETURN NEW;
END $$;
"""

# As in 0011, for the downgrade.
PREVIOUS_GUARD_INVITATION_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_invitation_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean := app.has_role(ARRAY['owner', 'admin']);
    ws_type text;
    ws_status text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.workspace_id IS DISTINCT FROM app.current_workspace() OR NOT manager THEN
            RAISE EXCEPTION 'not allowed to invite to this workspace'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        -- An Admin cannot make Admins, by invitation or otherwise.
        IF NEW.role = 'admin' AND NOT app.has_role(ARRAY['owner']) THEN
            RAISE EXCEPTION 'only the owner can invite an admin'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        SELECT w.type, w.status INTO ws_type, ws_status
        FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
        IF ws_status IS DISTINCT FROM 'active' THEN
            RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
        END IF;
        IF ws_type IS DISTINCT FROM 'organization' THEN
            RAISE EXCEPTION 'a personal workspace has no other members'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.expires_at <= now() OR NEW.expires_at > now() + interval '30 days' THEN
            RAISE EXCEPTION 'an invitation must expire within 30 days'
                USING ERRCODE = 'check_violation';
        END IF;
        -- Server-owned.
        NEW.created_by := app.current_user_id();
        NEW.created_at := now();
        NEW.use_count := 0;
        NEW.status := 'pending';
        NEW.responded_by := NULL;
        NEW.responded_at := NULL;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.workspace_id, NEW.kind, NEW.email, NEW.token_hash, NEW.role, NEW.max_uses,
        NEW.expires_at, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.kind, OLD.email, OLD.token_hash, OLD.role, OLD.max_uses,
        OLD.expires_at, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'an invitation cannot be rewritten'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'pending' AND NEW.status = 'revoked'
       AND (NEW.use_count, NEW.responded_by, NEW.responded_at)
           IS NOT DISTINCT FROM (OLD.use_count, OLD.responded_by, OLD.responded_at) THEN
        IF manager THEN
            -- By hand, only the Owner revokes an Admin invitation. The database's
            -- own revocations, from triggers on workspace_members (depth 2 and
            -- more), may revoke any: the app has no TRIGGER privilege, so no
            -- statement of its own runs that deep.
            IF OLD.role = 'admin' AND NOT app.has_role(ARRAY['owner'])
               AND pg_trigger_depth() < 2 THEN
                RAISE EXCEPTION 'only the owner can revoke an admin invitation'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NOT app.workspace_is_writable(OLD.workspace_id) THEN
                RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END IF;
    END IF;
    -- Otherwise the one change is the invitee accepting: whatever was sent, it
    -- counts one use by the caller, now.
    IF NOT app.invitation_acceptable(OLD.id) THEN
        RAISE EXCEPTION 'not allowed to change this invitation'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.use_count := OLD.use_count + 1;
    NEW.responded_by := app.current_user_id();
    NEW.responded_at := now();
    NEW.status := CASE
        WHEN OLD.kind = 'email' THEN 'accepted'
        WHEN OLD.max_uses IS NOT NULL AND OLD.use_count + 1 >= OLD.max_uses THEN 'exhausted'
        ELSE 'pending'
    END;
    RETURN NEW;
END $$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    # Same pattern as 0042: qrza_policy needs CREATE on the schema only to take
    # ownership, and grants as itself, since the migration owner does not inherit it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(PREVIEW_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {PREVIEW_FN} FROM PUBLIC")
    op.execute(f"ALTER FUNCTION {PREVIEW_FN} OWNER TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PREVIEW_FN} TO qrza_app")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    _run(GUARD_INVITATION_WRITE_SQL)


def downgrade() -> None:
    _run(PREVIOUS_GUARD_INVITATION_WRITE_SQL)
    op.execute(f"DROP FUNCTION {PREVIEW_FN}")
