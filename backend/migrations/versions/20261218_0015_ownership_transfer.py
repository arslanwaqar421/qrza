"""Workspace ownership transfer: offer, accept, decline and cancel.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-18

The Owner offers ownership to an active member; only one offer is pending per
workspace (``one_pending_transfer_per_workspace``, from 0003). Accepting runs in
one transaction, as the target:

1. The transfer moves from pending to accepted. ``guard_transfer_update`` lets
   the target do that only while they are an active member, the offer is
   unexpired, the workspace is active and its Owner is still the one who offered;
   it stamps ``responded_at`` with now(), whatever the client sent.
2. The target's membership becomes 'owner', then the previous Owner's 'admin'.
3. ``workspaces.owner_user_id`` names the target.

``app.ownership_accepted_now(ws, from, to)`` is the proof steps 2 and 3 need: the
caller is ``to`` and, in the current workspace, a transfer from ``from`` to
``to`` is accepted with ``responded_at = now()``, which only the transaction
that accepted it can see (now() is fixed per transaction and the guard sets it).
It runs as the caller, under the transfer policies, so it reads nothing the
caller could not. ``guard_member_update``, ``members_update`` and
``guard_workspace_update`` accept those three changes, and no other change of
'owner' or ``owner_user_id``, only with that proof. The deferred
``check_workspace_owner`` and ``one_owner_per_workspace`` still require exactly
one active Owner, named by the workspace, at commit.

Also:

- ``transfers_update`` lets the target reach the transfer as well as the Owner.
  ``guard_transfer_update`` allows only: the Owner who offered cancelling, the
  target accepting or declining, or either of them marking an offer past its
  expiry as expired. Nothing else on the row changes and every end is final.
- ``check_transfer_accepted`` (deferred) refuses to commit an accepted transfer
  unless the workspace now names its target as Owner, so an acceptance never
  stands without the hand-over.
- ``guard_transfer_insert`` refuses offers in a personal or archived workspace and
  expiries beyond 7 days (the service's offer lifetime), and makes status,
  responded_at and created_at server-owned.
- ``end_transfers_to_former_member`` (AFTER UPDATE on ``workspace_members``)
  cancels a pending transfer to someone whose membership just ended (left or
  removed), so it no longer holds the workspace's one pending slot and cannot be
  accepted after a re-invite. It runs as the caller, not as a definer, so it
  needs no new privilege. An Admin who removes the target cannot otherwise see
  the transfer, so ``transfers_end_with_membership`` (SELECT and UPDATE, for
  qrza_app) reaches a transfer to a former member only from inside a trigger
  (``pg_trigger_depth() > 0``), and ``guard_transfer_update`` lets the
  cancellation through only from inside a trigger on another table
  (``pg_trigger_depth() > 1``) and only once the target is no longer an active
  member. A statement a client sends runs outside any trigger, so neither
  opens a path to clients.
- Decline and cancel stay allowed in an archived workspace: they only clear a
  stale offer. Accepting needs an active workspace.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROOF_FN = "app.ownership_accepted_now(uuid, uuid, uuid)"
INSERT_GUARD_FN = "app.guard_transfer_insert()"
END_FN = "app.end_transfers_to_former_member()"
CHECK_FN = "app.check_transfer_accepted()"

PROOF_SQL = """
-- This transaction accepted, as the caller, a transfer of the current workspace
-- from p_from to the caller. Runs as the caller: the transfer policies decide
-- what it can read.
CREATE FUNCTION app.ownership_accepted_now(ws uuid, p_from uuid, p_to uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(ws = app.current_workspace() AND p_to = app.current_user_id(), false)
        AND EXISTS (
            SELECT 1 FROM qrza.ownership_transfers t
            WHERE t.workspace_id = ws
              AND t.from_user_id = p_from
              AND t.to_user_id = p_to
              AND t.status = 'accepted'
              AND t.responded_at = now()
        )
$$;
"""

GUARDS_SQL = """
CREATE FUNCTION app.guard_transfer_insert() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    ws_type text;
    ws_status text;
BEGIN
    SELECT w.type, w.status INTO ws_type, ws_status
    FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
    -- A workspace out of sight is left to the insert policy to refuse.
    IF ws_type IS NOT NULL THEN
        IF ws_type <> 'organization' THEN
            RAISE EXCEPTION 'a personal workspace cannot be handed over'
                USING ERRCODE = 'check_violation';
        END IF;
        IF ws_status <> 'active' THEN
            RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.expires_at <= now() OR NEW.expires_at > now() + interval '7 days' THEN
        RAISE EXCEPTION 'a transfer must expire within 7 days'
            USING ERRCODE = 'check_violation';
    END IF;
    -- Server-owned.
    NEW.status := 'pending';
    NEW.responded_at := NULL;
    NEW.created_at := now();
    RETURN NEW;
END $$;

-- A pending transfer ends once: cancelled by the Owner who offered it, accepted
-- or declined by its target, marked expired by either once past its expiry, or
-- cancelled by end_transfers_to_former_member (the trigger on workspace_members;
-- no statement a client sends runs at that depth) once its target is no longer
-- a member.
CREATE OR REPLACE FUNCTION app.guard_transfer_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    caller uuid := app.current_user_id();
    caller_role text := app.member_role(OLD.workspace_id);
BEGIN
    IF OLD.status <> 'pending'
       OR (NEW.id, NEW.workspace_id, NEW.from_user_id, NEW.to_user_id,
           NEW.expires_at, NEW.created_at)
          IS DISTINCT FROM
          (OLD.id, OLD.workspace_id, OLD.from_user_id, OLD.to_user_id,
           OLD.expires_at, OLD.created_at) THEN
        RAISE EXCEPTION 'only the status of a pending transfer can change'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.status = 'cancelled' AND caller = OLD.from_user_id AND caller_role = 'owner' THEN
        NULL;
    ELSIF NEW.status = 'cancelled' AND pg_trigger_depth() > 1
          AND NOT app.is_active_member(OLD.workspace_id, OLD.to_user_id) THEN
        NULL;
    ELSIF NEW.status IN ('accepted', 'declined') AND caller = OLD.to_user_id
          AND caller_role IN ('admin', 'member', 'viewer') AND OLD.expires_at > now()
          AND (NEW.status = 'declined' OR EXISTS (
              SELECT 1 FROM qrza.workspaces w
              WHERE w.id = OLD.workspace_id AND w.status = 'active'
                AND w.owner_user_id = OLD.from_user_id
          )) THEN
        NULL;
    ELSIF NEW.status = 'expired' AND OLD.expires_at <= now()
          AND caller IN (OLD.from_user_id, OLD.to_user_id) AND caller_role IS NOT NULL THEN
        NULL;
    ELSE
        RAISE EXCEPTION 'not allowed to change this transfer'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.responded_at := now();
    RETURN NEW;
END $$;

-- 0009's role matrix, plus the two role changes of an accepted ownership transfer.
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
    -- 'owner' moves only by an ownership transfer this transaction accepted: the
    -- target (the caller) becomes Owner, then the Owner who offered becomes Admin.
    IF NEW.role IS DISTINCT FROM OLD.role AND 'owner' IN (OLD.role, NEW.role)
       AND NEW.status = 'active'
       AND ((NEW.role = 'owner' AND OLD.user_id = app.current_user_id()
             AND app.ownership_accepted_now(
                 OLD.workspace_id,
                 (SELECT w.owner_user_id FROM qrza.workspaces w WHERE w.id = OLD.workspace_id),
                 OLD.user_id))
            OR (OLD.role = 'owner' AND NEW.role = 'admin'
                AND app.ownership_accepted_now(OLD.workspace_id, OLD.user_id,
                                               app.current_user_id()))) THEN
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

-- 0003's rules, and owner_user_id changes only to the target of a transfer this
-- transaction accepted, from the Owner who offered it.
CREATE OR REPLACE FUNCTION app.guard_workspace_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.id, NEW.type, NEW.personal_owner_id, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.type, OLD.personal_owner_id, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'workspace identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (NEW.status, NEW.archived_at, NEW.archived_by, NEW.owner_user_id, NEW.currency_locked_at)
       IS DISTINCT FROM
       (OLD.status, OLD.archived_at, OLD.archived_by, OLD.owner_user_id, OLD.currency_locked_at)
       AND app.member_role(OLD.id) IS DISTINCT FROM 'owner' THEN
        RAISE EXCEPTION 'only the owner can archive, restore or hand over a workspace'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.owner_user_id IS DISTINCT FROM OLD.owner_user_id
       AND NOT app.ownership_accepted_now(OLD.id, OLD.owner_user_id, NEW.owner_user_id) THEN
        RAISE EXCEPTION 'the owner changes only by accepting an ownership transfer'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
"""

# When a membership ends, so does a pending transfer to that person. Runs as the
# caller; transfers_end_with_membership lets it reach the row.
END_SQL = """
CREATE FUNCTION app.end_transfers_to_former_member() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    UPDATE qrza.ownership_transfers t SET status = 'cancelled'
    WHERE t.workspace_id = NEW.workspace_id
      AND t.to_user_id = NEW.user_id
      AND t.status = 'pending';
    RETURN NULL;
END $$;
"""

# At commit: an accepted transfer left the workspace in its target's hands.
CHECK_SQL = """
CREATE FUNCTION app.check_transfer_accepted() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM qrza.workspaces w
        WHERE w.id = NEW.workspace_id AND w.owner_user_id = NEW.to_user_id
    ) THEN
        RAISE EXCEPTION 'an accepted transfer hands the workspace over in the same transaction'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END $$;
"""

TRIGGERS_SQL = """
CREATE TRIGGER guard_transfer_insert BEFORE INSERT ON qrza.ownership_transfers
    FOR EACH ROW EXECUTE FUNCTION app.guard_transfer_insert();
CREATE CONSTRAINT TRIGGER check_transfer_accepted
    AFTER UPDATE ON qrza.ownership_transfers
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.status = 'accepted' AND OLD.status <> 'accepted')
    EXECUTE FUNCTION app.check_transfer_accepted();
CREATE TRIGGER end_transfers_to_former_member AFTER UPDATE ON qrza.workspace_members
    FOR EACH ROW WHEN (OLD.status = 'active' AND NEW.status <> 'active')
    EXECUTE FUNCTION app.end_transfers_to_former_member();
"""

POLICIES_SQL = """
DROP POLICY transfers_update ON qrza.ownership_transfers;
CREATE POLICY transfers_update ON qrza.ownership_transfers FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner']) OR to_user_id = app.current_user_id())
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner']) OR to_user_id = app.current_user_id())
    );

-- Only end_transfers_to_former_member, inside the trigger on workspace_members,
-- reaches a transfer to a former member this way; guard_transfer_update allows
-- nothing there but cancelling it.
CREATE POLICY transfers_end_with_membership_select ON qrza.ownership_transfers FOR SELECT
    TO qrza_app
    USING (
        workspace_id = app.current_workspace() AND pg_trigger_depth() > 0
        AND NOT app.is_active_member(workspace_id, to_user_id)
    );
CREATE POLICY transfers_end_with_membership ON qrza.ownership_transfers FOR UPDATE
    TO qrza_app
    USING (
        workspace_id = app.current_workspace() AND pg_trigger_depth() > 0
        AND status = 'pending' AND NOT app.is_active_member(workspace_id, to_user_id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace() AND pg_trigger_depth() > 0
        AND status = 'cancelled'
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
                 AND app.invitation_accepted_now(workspace_id, role, joined_via, invited_by))
             OR (user_id = app.current_user_id() AND status = 'active' AND role = 'owner'
                 AND app.ownership_accepted_now(
                     workspace_id,
                     (SELECT w.owner_user_id FROM qrza.workspaces w WHERE w.id = workspace_id),
                     user_id)))
    );
"""

# As in 0003 (transfers_update) and 0009 (members_update), for the downgrade.
PREVIOUS_POLICIES_SQL = """
DROP POLICY transfers_end_with_membership ON qrza.ownership_transfers;
DROP POLICY transfers_end_with_membership_select ON qrza.ownership_transfers;
DROP POLICY transfers_update ON qrza.ownership_transfers;
CREATE POLICY transfers_update ON qrza.ownership_transfers FOR UPDATE
    USING (workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner']))
    WITH CHECK (workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner']));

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
"""

# As in 0003 (guard_transfer_update, guard_workspace_update) and 0009
# (guard_member_update), for the downgrade.
PREVIOUS_GUARDS_SQL = """
CREATE OR REPLACE FUNCTION app.guard_transfer_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.status <> 'pending' OR NEW.status <> 'cancelled'
       OR (NEW.id, NEW.workspace_id, NEW.from_user_id, NEW.to_user_id,
           NEW.expires_at, NEW.created_at)
          IS DISTINCT FROM
          (OLD.id, OLD.workspace_id, OLD.from_user_id, OLD.to_user_id,
           OLD.expires_at, OLD.created_at) THEN
        RAISE EXCEPTION 'only cancelling a pending transfer is allowed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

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

CREATE OR REPLACE FUNCTION app.guard_workspace_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.id, NEW.type, NEW.personal_owner_id, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.type, OLD.personal_owner_id, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'workspace identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (NEW.status, NEW.archived_at, NEW.archived_by, NEW.owner_user_id, NEW.currency_locked_at)
       IS DISTINCT FROM
       (OLD.status, OLD.archived_at, OLD.archived_by, OLD.owner_user_id, OLD.currency_locked_at)
       AND app.member_role(OLD.id) IS DISTINCT FROM 'owner' THEN
        RAISE EXCEPTION 'only the owner can archive, restore or hand over a workspace'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(PROOF_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {PROOF_FN} FROM PUBLIC")
    # The guards and policies that call it run as the caller.
    op.execute(f"GRANT EXECUTE ON FUNCTION {PROOF_FN} TO qrza_app")
    _run(GUARDS_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {INSERT_GUARD_FN} FROM PUBLIC")
    _run(CHECK_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {CHECK_FN} FROM PUBLIC")
    _run(END_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {END_FN} FROM PUBLIC")
    _run(TRIGGERS_SQL)
    _run(POLICIES_SQL)


def downgrade() -> None:
    _run(PREVIOUS_POLICIES_SQL)
    op.execute("DROP TRIGGER end_transfers_to_former_member ON qrza.workspace_members")
    op.execute("DROP TRIGGER check_transfer_accepted ON qrza.ownership_transfers")
    op.execute("DROP TRIGGER guard_transfer_insert ON qrza.ownership_transfers")
    _run(PREVIOUS_GUARDS_SQL)
    op.execute(f"DROP FUNCTION {END_FN}")
    op.execute(f"DROP FUNCTION {CHECK_FN}")
    op.execute(f"DROP FUNCTION {INSERT_GUARD_FN}")
    op.execute(f"DROP FUNCTION {PROOF_FN}")
