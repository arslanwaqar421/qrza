"""A removed member comes back only through an invitation made after the removal.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-18

Until now a member who was removed could rejoin at once with any invitation that
was still pending, such as the multi-use link they joined through, or come back
through that link with a second account. Now:

- ``workspace_members`` gains two server-owned columns, set by
  ``stamp_member_history`` whatever a client sends: ``joined_via_invitation_id``,
  the invitation the member joined or last rejoined through, and ``removed_at``,
  when they were last removed. ``removed_at`` stays set after they rejoin or leave.
- ``revoke_removed_member_invitations``: removing someone revokes, in the same
  statement, the invitation they joined through if it is still pending, and every
  pending email invitation to their email in the workspace.
- ``invitation_acceptable`` refuses an invitation to someone who was removed from
  the workspace at or after the invitation was created, whatever their membership
  is now. It answers false, as for any other invitation that cannot be accepted,
  so the invitee learns nothing about why.
- ``invitation_accepted_now`` refuses the same, so ``guard_member_update``'s
  rejoin branch and the membership policies that call it cannot reactivate such
  a membership even if the acceptance were recorded some other way.
- ``guard_invitation_write`` lets those database revocations (and only those)
  revoke an Admin invitation when an Admin removes someone.

A member who left on their own, and was never removed after the invitation was
made, may still rejoin with a pending invitation, as before.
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
                AND r.removed_at >= i.created_at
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
                AND r.removed_at >= i.created_at
          )
    )
$$;
"""

COLUMNS_SQL = """
ALTER TABLE qrza.workspace_members
    ADD COLUMN joined_via_invitation_id uuid REFERENCES qrza.workspace_invitations (id),
    ADD COLUMN removed_at timestamptz;
-- Backfill without firing the guard triggers or meeting row-level security: a
-- column rewrite (same type) computes every row's value from the old row.
ALTER TABLE qrza.workspace_members
    ALTER COLUMN removed_at TYPE timestamptz
    USING (CASE WHEN status = 'removed' THEN left_at END);
"""

NEW_DEFINER_SQL = """
-- Server-owned membership history. Whatever a client sends, joined_via_invitation_id
-- is the invitation this transaction accepted when the member joins or rejoins
-- (and otherwise stays), and removed_at is stamped when they are removed (and
-- otherwise stays, through rejoining and leaving). It reads the accepted
-- invitation, which the invitee no longer sees, so it runs as qrza_policy.
CREATE FUNCTION app.stamp_member_history() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    joining boolean := TG_OP = 'INSERT';
    accepted uuid;
BEGIN
    IF NOT joining THEN
        joining := OLD.status <> 'active' AND NEW.status = 'active';
    END IF;
    IF joining THEN
        IF NEW.joined_via IN ('email_invitation', 'link_invitation')
           AND NEW.user_id = app.current_user_id() THEN
            SELECT i.id INTO accepted FROM qrza.workspace_invitations i
            WHERE i.workspace_id = NEW.workspace_id
              AND i.token_hash = app.presented_invitation_hash()
              AND i.responded_by = app.current_user_id()
              AND i.responded_at = now();
        END IF;
        NEW.joined_via_invitation_id := accepted;
    ELSE
        NEW.joined_via_invitation_id := OLD.joined_via_invitation_id;
    END IF;
    IF TG_OP = 'INSERT' THEN
        NEW.removed_at := NULL;
    ELSIF OLD.status = 'active' AND NEW.status = 'removed' THEN
        NEW.removed_at := now();
    ELSE
        NEW.removed_at := OLD.removed_at;
    END IF;
    RETURN NEW;
END $$;

-- From revoke_removed_member_invitations only: the pending email invitation, in
-- the current workspace, is addressed to the email of someone removed from it in
-- this transaction, and the caller manages the workspace. Nothing about anyone
-- not removed just now.
CREATE FUNCTION app.invitation_for_removed_member(inv uuid, member uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce(app.member_role(app.current_workspace()) IN ('owner', 'admin'), false)
       AND EXISTS (
        SELECT 1 FROM qrza.workspace_invitations i
        JOIN qrza.workspace_members m ON m.workspace_id = i.workspace_id
        JOIN qrza.users u ON u.id = m.user_id
        WHERE i.id = inv
          AND i.workspace_id = app.current_workspace()
          AND i.kind = 'email' AND i.status = 'pending'
          AND m.user_id = member AND m.status = 'removed' AND m.removed_at = now()
          AND u.email OPERATOR(public.=) i.email
    )
$$;
"""

NEW_DEFINER_FUNCTIONS = {
    # function: roles that may execute it (besides qrza_owner, for triggers).
    "app.stamp_member_history()": None,
    "app.invitation_for_removed_member(uuid, uuid)": "qrza_app",
}

INVOKER_SQL = """
-- Removing someone revokes, in the same statement, the invitation they joined
-- through if it is still pending (a link stays pending until used up), and every
-- pending email invitation to them in the workspace, so neither brings them back,
-- not even with another account. It runs as the caller, a manager, after the row
-- changed; guard_invitation_write records each as a revocation.
CREATE FUNCTION app.revoke_removed_member_invitations() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    UPDATE qrza.workspace_invitations i SET status = 'revoked'
    WHERE i.workspace_id = NEW.workspace_id
      AND i.status = 'pending'
      AND (i.id = NEW.joined_via_invitation_id
           OR (i.kind = 'email' AND app.invitation_for_removed_member(i.id, NEW.user_id)));
    RETURN NULL;
END $$;
"""

INVOKER_FUNCTIONS = ("app.revoke_removed_member_invitations()",)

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

TRIGGERS_SQL = """
-- BEFORE triggers fire in name order: this one before guard_member_state and
-- guard_member_update, so they see the server-owned columns already set.
CREATE TRIGGER guard_member_history BEFORE INSERT OR UPDATE ON qrza.workspace_members
    FOR EACH ROW EXECUTE FUNCTION app.stamp_member_history();
CREATE TRIGGER revoke_removed_member_invitations AFTER UPDATE ON qrza.workspace_members
    FOR EACH ROW
    WHEN (OLD.status = 'active' AND NEW.status = 'removed')
    EXECUTE FUNCTION app.revoke_removed_member_invitations();
"""

# As in 0009, for the downgrade.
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
            IF OLD.role = 'admin' AND NOT app.has_role(ARRAY['owner']) THEN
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
    _run(COLUMNS_SQL)
    _as_policy_role(REPLACED_DEFINER_SQL)

    # Same pattern as 0009: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(NEW_DEFINER_SQL)
    for fn, roles in NEW_DEFINER_FUNCTIONS.items():
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        if roles:
            op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {roles}")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    for fn in NEW_DEFINER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_owner")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    _run(INVOKER_SQL)
    for fn in INVOKER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(GUARD_INVITATION_WRITE_SQL)
    _run(TRIGGERS_SQL)


def downgrade() -> None:
    op.execute("DROP TRIGGER revoke_removed_member_invitations ON qrza.workspace_members")
    op.execute("DROP TRIGGER guard_member_history ON qrza.workspace_members")
    _run(PREVIOUS_GUARD_INVITATION_WRITE_SQL)
    for fn in (*INVOKER_FUNCTIONS, *reversed(NEW_DEFINER_FUNCTIONS)):
        op.execute(f"DROP FUNCTION {fn}")
    _as_policy_role(PREVIOUS_DEFINER_SQL)
    op.execute(
        "ALTER TABLE qrza.workspace_members"
        " DROP COLUMN removed_at, DROP COLUMN joined_via_invitation_id"
    )
