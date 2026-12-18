"""Workspace invitations: managers create and revoke them, invitees accept them.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-18

Accepting runs before the invitee is a member, so no member policy lets them see
the invitation. The flow, all in one transaction:

1. ``app.workspace_invitation_for_token`` (read-only, SECURITY DEFINER) takes a
   transaction-level advisory lock on the token hash, then returns only the
   invitation's id and workspace. Concurrent accepts of one token queue here.
2. The app sets the workspace in context and the presented hash in
   ``app.invitation_token_hash``. ``invitations_invitee_*`` then show and let the
   invitee update that one invitation, and only while it is pending, unexpired,
   not used up, in an active organization workspace, issued by someone who may
   still issue it (an active Owner, or an active Admin for a non-Admin role) and
   (for an email invitation) addressed to the caller's own, verified email.
3. The update records the acceptance: ``guard_invitation_write`` ignores what
   the app sent and counts one use, stamps the caller and now() and moves the
   status on.
4. The invitee inserts (or, after leaving earlier, reactivates) their own
   membership, which the policies allow only with the role, kind and inviter of
   an invitation this transaction just accepted (``app.invitation_accepted_now``).

Also:

- ``guard_invitation_write`` makes created_by the caller (the insert policy never
  checked it) and refuses invitations to personal or archived workspaces,
  expiries outside 30 days and Admin invitations from anyone but the Owner. A
  manager may only revoke a pending invitation, and only the Owner an Admin
  invitation.
- ``revoke_former_manager_invitations``: when a manager leaves, is removed or is
  demoted, the pending invitations they can no longer issue are revoked in the
  same statement.
- ``guard_member_state``: memberships of an archived workspace are read-only, and
  leaving or being removed waits until the person has no open balance in any
  group of the workspace.
- ``guard_workspace_archived``: an archived workspace only changes by being
  restored.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRESENTED_SQL = """
-- The hash of the invitation token the caller presented, for this transaction only.
CREATE FUNCTION app.presented_invitation_hash() RETURNS bytea
LANGUAGE sql STABLE PARALLEL SAFE SET search_path = pg_catalog AS $$
    SELECT decode(nullif(current_setting('app.invitation_token_hash', true), ''), 'hex')
$$;
"""

DEFINER_SQL = """
-- Accepting step 1: the invitation a token belongs to, and nothing else about it.
-- The lock serialises every accept of one token until its transaction ends.
CREATE FUNCTION app.workspace_invitation_for_token(p_token_hash bytea)
RETURNS TABLE (id uuid, workspace_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
#variable_conflict use_column
BEGIN
    IF app.current_user_id() IS NULL OR octet_length(p_token_hash) IS DISTINCT FROM 32 THEN
        RETURN;
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'accepting an invitation needs read committed isolation'
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    PERFORM pg_advisory_xact_lock(
        hashtextextended('workspace-invitation:' || encode(p_token_hash, 'hex'), 0)
    );
    RETURN QUERY
        SELECT i.id, i.workspace_id FROM qrza.workspace_invitations i
        WHERE i.token_hash = p_token_hash;
END $$;

-- The presented invitation can be accepted by the caller, in the current workspace.
CREATE FUNCTION app.invitation_acceptable(inv uuid) RETURNS boolean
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
CREATE FUNCTION app.invitation_accepted_now(ws uuid, p_role text, p_via text, p_inviter uuid)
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

-- Archived workspaces are read-only; leaving or removal waits for zero balances.
CREATE FUNCTION app.guard_member_state() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW IS NOT DISTINCT FROM OLD THEN
        RETURN NEW;
    END IF;
    IF EXISTS (
        SELECT 1 FROM qrza.workspaces w WHERE w.id = OLD.workspace_id AND w.status <> 'active'
    ) THEN
        RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'active' AND NEW.status <> 'active' AND EXISTS (
        SELECT 1 FROM qrza.debts d
        WHERE d.workspace_id = OLD.workspace_id
          AND OLD.user_id IN (d.debtor_user_id, d.creditor_user_id)
          AND d.status IN ('open', 'partially_settled')
    ) THEN
        RAISE EXCEPTION 'open_balances: settle or write off balances first'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

DEFINER_FUNCTIONS = {
    # function: roles that may execute it (besides qrza_owner, for triggers).
    "app.workspace_invitation_for_token(bytea)": "qrza_app",
    "app.invitation_acceptable(uuid)": "qrza_app",
    "app.invitation_accepted_now(uuid, text, text, uuid)": "qrza_app",
    "app.guard_member_state()": None,
}

INVOKER_SQL = """
CREATE FUNCTION app.guard_invitation_write() RETURNS trigger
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

-- A manager who is leaving, being removed or being demoted: revoke the pending
-- invitations they will no longer be able to issue, in the same statement. It
-- fires after the guards, before the row changes, so whoever makes the change is
-- still allowed to reach the invitations (the Owner, or the Admin who leaves).
CREATE FUNCTION app.revoke_former_manager_invitations() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    UPDATE qrza.workspace_invitations i SET status = 'revoked'
    WHERE i.workspace_id = OLD.workspace_id
      AND i.created_by = OLD.user_id
      AND i.status = 'pending'
      AND NOT (NEW.status = 'active'
               AND (NEW.role = 'owner' OR (NEW.role = 'admin' AND i.role <> 'admin')));
    RETURN NEW;
END $$;

-- An archived workspace only changes by being restored (guard_workspace_update
-- leaves that to the Owner).
CREATE FUNCTION app.guard_workspace_archived() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.status = 'archived' AND NEW.status = 'archived' AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

INVOKER_FUNCTIONS = (
    "app.guard_invitation_write()",
    "app.revoke_former_manager_invitations()",
    "app.guard_workspace_archived()",
)

# 0003's role matrix, plus one way back for an ended membership: its own member
# rejoining through an invitation accepted in this transaction.
GUARD_MEMBER_UPDATE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_member_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    caller_role text := app.member_role(OLD.workspace_id);
    manages_target boolean := caller_role = 'owner'
        OR (caller_role = 'admin' AND OLD.role IN ('member', 'viewer'));
BEGIN
    IF OLD.status <> 'active' THEN
        IF NEW IS NOT DISTINCT FROM OLD THEN
            RETURN NEW;
        END IF;
        IF NEW.status = 'active'
           AND (NEW.workspace_id, NEW.user_id) = (OLD.workspace_id, OLD.user_id)
           AND OLD.user_id = app.current_user_id()
           AND NEW.role IN ('admin', 'member', 'viewer')
           AND app.invitation_accepted_now(NEW.workspace_id, NEW.role, NEW.joined_via,
                                           NEW.invited_by) THEN
            NEW.joined_at := now();
            NEW.left_at := NULL;
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'an ended membership cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (NEW.workspace_id, NEW.user_id, NEW.joined_via, NEW.invited_by, NEW.joined_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.user_id, OLD.joined_via, OLD.invited_by, OLD.joined_at) THEN
        RAISE EXCEPTION 'membership history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.role IS DISTINCT FROM OLD.role
       AND ('owner' IN (OLD.role, NEW.role) OR NOT coalesce(manages_target, false)
            OR (caller_role = 'admin' AND NEW.role NOT IN ('member', 'viewer'))) THEN
        RAISE EXCEPTION 'not allowed to change this member''s role'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF OLD.role = 'owner' THEN
            RAISE EXCEPTION 'the owner cannot leave or be removed'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF NEW.status = 'left' AND NEW.user_id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'only the member can leave'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF NEW.status = 'removed' AND NOT coalesce(manages_target, false) THEN
            RAISE EXCEPTION 'not allowed to remove this member'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""

# As in 0003, for the downgrade.
PREVIOUS_GUARD_MEMBER_UPDATE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_member_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    caller_role text := app.member_role(OLD.workspace_id);
    manages_target boolean := caller_role = 'owner'
        OR (caller_role = 'admin' AND OLD.role IN ('member', 'viewer'));
BEGIN
    IF (NEW.workspace_id, NEW.user_id, NEW.joined_via, NEW.invited_by, NEW.joined_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.user_id, OLD.joined_via, OLD.invited_by, OLD.joined_at) THEN
        RAISE EXCEPTION 'membership history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status <> 'active' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'an ended membership cannot be changed'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.role IS DISTINCT FROM OLD.role
       AND ('owner' IN (OLD.role, NEW.role) OR NOT coalesce(manages_target, false)
            OR (caller_role = 'admin' AND NEW.role NOT IN ('member', 'viewer'))) THEN
        RAISE EXCEPTION 'not allowed to change this member''s role'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF OLD.role = 'owner' THEN
            RAISE EXCEPTION 'the owner cannot leave or be removed'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF NEW.status = 'left' AND NEW.user_id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'only the member can leave'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF NEW.status = 'removed' AND NOT coalesce(manages_target, false) THEN
            RAISE EXCEPTION 'not allowed to remove this member'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""

TRIGGERS_SQL = """
CREATE TRIGGER guard_invitation_write BEFORE INSERT OR UPDATE ON qrza.workspace_invitations
    FOR EACH ROW EXECUTE FUNCTION app.guard_invitation_write();
CREATE TRIGGER guard_member_state BEFORE UPDATE ON qrza.workspace_members
    FOR EACH ROW EXECUTE FUNCTION app.guard_member_state();
-- BEFORE triggers fire in name order: this one after the guard_member_* checks.
CREATE TRIGGER revoke_former_manager_invitations BEFORE UPDATE ON qrza.workspace_members
    FOR EACH ROW
    WHEN (OLD.status = 'active' AND OLD.role IN ('owner', 'admin')
          AND (NEW.status <> 'active' OR NEW.role IS DISTINCT FROM OLD.role))
    EXECUTE FUNCTION app.revoke_former_manager_invitations();
CREATE TRIGGER guard_workspace_archived BEFORE UPDATE ON qrza.workspaces
    FOR EACH ROW EXECUTE FUNCTION app.guard_workspace_archived();
"""

# Accepting is the app's, never a report's: these policies are for qrza_app only.
POLICIES_SQL = """
DROP POLICY members_insert ON qrza.workspace_members;
CREATE POLICY members_insert ON qrza.workspace_members FOR INSERT
    WITH CHECK (
        user_id = app.current_user_id()
        AND (
            (role = 'owner' AND joined_via = 'created'
                AND app.workspace_is_unclaimed(workspace_id))
            OR (workspace_id = app.current_workspace() AND status = 'active'
                AND role IN ('admin', 'member', 'viewer')
                AND joined_via IN ('email_invitation', 'link_invitation')
                AND app.invitation_accepted_now(workspace_id, role, joined_via, invited_by))
        )
    );

DROP POLICY members_update ON qrza.workspace_members;
CREATE POLICY members_update ON qrza.workspace_members FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner'])
             OR (app.has_role(ARRAY['admin']) AND role <> 'owner')
             OR user_id = app.current_user_id())
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner'])
             OR (app.has_role(ARRAY['admin']) AND role <> 'owner')
             OR (user_id = app.current_user_id() AND status = 'left')
             OR (user_id = app.current_user_id() AND status = 'active'
                 AND app.invitation_accepted_now(workspace_id, role, joined_via, invited_by)))
    );

CREATE POLICY invitations_invitee_select ON qrza.workspace_invitations FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND token_hash = app.presented_invitation_hash()
        AND app.invitation_acceptable(id)
    );
CREATE POLICY invitations_invitee_update ON qrza.workspace_invitations FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND token_hash = app.presented_invitation_hash()
        AND app.invitation_acceptable(id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND token_hash = app.presented_invitation_hash()
        AND responded_by = app.current_user_id()
    );
"""

# As in 0003, for the downgrade.
PREVIOUS_POLICIES_SQL = """
DROP POLICY invitations_invitee_update ON qrza.workspace_invitations;
DROP POLICY invitations_invitee_select ON qrza.workspace_invitations;

DROP POLICY members_insert ON qrza.workspace_members;
CREATE POLICY members_insert ON qrza.workspace_members FOR INSERT
    WITH CHECK (
        user_id = app.current_user_id() AND role = 'owner'
        AND joined_via = 'created' AND app.workspace_is_unclaimed(workspace_id)
    );

DROP POLICY members_update ON qrza.workspace_members;
CREATE POLICY members_update ON qrza.workspace_members FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner'])
             OR (app.has_role(ARRAY['admin']) AND role <> 'owner')
             OR user_id = app.current_user_id())
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner'])
             OR (app.has_role(ARRAY['admin']) AND role <> 'owner')
             OR (user_id = app.current_user_id() AND status = 'left'))
    );
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    op.execute("GRANT SELECT ON qrza.workspace_invitations TO qrza_policy")

    _run(PRESENTED_SQL)
    op.execute("REVOKE ALL ON FUNCTION app.presented_invitation_hash() FROM PUBLIC")
    # The definer helpers below call it as qrza_policy.
    op.execute("GRANT EXECUTE ON FUNCTION app.presented_invitation_hash() TO qrza_app, qrza_policy")

    # Same pattern as 0003 to 0008: qrza_policy needs CREATE on the schema only to
    # take ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(DEFINER_SQL)
    for fn, roles in DEFINER_FUNCTIONS.items():
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        if roles:
            op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {roles}")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    # The table owner needs EXECUTE to attach the trigger, and the guards that call
    # the helpers run as the caller, owner included. qrza_owner doesn't inherit
    # qrza_policy's rights, so grant as qrza_policy.
    op.execute("SET LOCAL ROLE qrza_policy")
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_owner")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    _run(INVOKER_SQL)
    for fn in INVOKER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(GUARD_MEMBER_UPDATE_SQL)
    _run(TRIGGERS_SQL)
    _run(POLICIES_SQL)


def downgrade() -> None:
    _run(PREVIOUS_POLICIES_SQL)
    op.execute("DROP TRIGGER guard_workspace_archived ON qrza.workspaces")
    op.execute("DROP TRIGGER revoke_former_manager_invitations ON qrza.workspace_members")
    op.execute("DROP TRIGGER guard_member_state ON qrza.workspace_members")
    op.execute("DROP TRIGGER guard_invitation_write ON qrza.workspace_invitations")
    _run(PREVIOUS_GUARD_MEMBER_UPDATE_SQL)
    for fn in (*INVOKER_FUNCTIONS, *reversed(DEFINER_FUNCTIONS)):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP FUNCTION app.presented_invitation_hash()")
    op.execute("REVOKE SELECT ON qrza.workspace_invitations FROM qrza_policy")
