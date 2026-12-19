"""Groups keep a manager; removing a member keeps the shared invite links.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-19

Group managers (API spec 3.2): a group's creator while they may record expenses,
or an Owner or Admin who takes part in it. ``guard_participant_balance`` already
refuses ending the last manager's own participation, but a group could still be
left without one when its manager left the workspace, was removed from it or
had their role lowered, and nobody could then manage it again.

- ``app.group_lacks_manager`` (read-only, SECURITY DEFINER, only from a trigger)
  answers whether a group of the current workspace has active participants and
  none of them manages it.
- ``app.is_handover_target``: that, the person is the workspace's active Owner,
  and ``hand_over_unmanaged_groups`` marked that group for the transaction
  (``qrza.handover_group``), so no other trigger gets these rights.
- ``hand_over_unmanaged_groups`` (AFTER UPDATE on workspace_members, runs as the
  caller, after ``end_former_member_participations``): when someone's membership
  ends or their role changes, every group of theirs left without a manager is
  handed to the workspace Owner, who becomes (or again becomes) a participant
  and so manages it. Archived groups too, so they can still be restored. Groups
  with nobody left in them are left alone. ``app.groups_to_check_for_handover``
  and ``app.lock_unmanaged_group`` (SECURITY DEFINER, only from a trigger) list
  the person's groups and take each one's participant lock before checking it,
  so two changes made at once cannot both miss a group left unmanaged. A
  change outside the workspace in context hands nothing over.
- ``participants_*_handover`` let that trigger (and nothing at depth 0) read,
  add and reactivate exactly that participation, and ``guard_participant_write``
  allows it.

Shared links: ``revoke_removed_member_invitations`` no longer revokes the link a
removed member joined through, which other people still use. The removed account
still cannot use it (``invitation_acceptable`` refuses invitations made before
the removal, since 0011); pending email invitations to them are still revoked.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0025"
down_revision: str | Sequence[str] | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFINER_SQL = """
-- True only from a trigger: the group, in the current workspace, has active
-- participants and none of them manages it.
CREATE FUNCTION app.group_lacks_manager(g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce(pg_trigger_depth() > 0 AND EXISTS (
        SELECT 1 FROM qrza.groups gr
        WHERE gr.id = g AND gr.workspace_id = app.current_workspace()
          AND EXISTS (
              SELECT 1 FROM qrza.group_participants p
              WHERE p.group_id = gr.id AND p.status = 'active'
          )
          AND NOT EXISTS (
              SELECT 1 FROM qrza.group_participants p
              JOIN qrza.workspace_members m ON m.workspace_id = p.workspace_id
               AND m.user_id = p.user_id AND m.status = 'active'
              WHERE p.group_id = gr.id AND p.status = 'active'
                AND (m.role IN ('owner', 'admin')
                     OR (m.role = 'member' AND p.user_id = gr.created_by))
          )
    ), false)
$$;

-- True only from hand_over_unmanaged_groups, while it hands this group over
-- (it marks the group for the transaction): ``who`` is the current workspace's
-- active Owner and the group lacks a manager, so the Owner may be made its
-- participant. No other trigger gets these rights.
CREATE FUNCTION app.is_handover_target(g uuid, who uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce(pg_trigger_depth() > 0
        AND current_setting('qrza.handover_group', true) = g::text
        AND EXISTS (
        SELECT 1 FROM qrza.workspace_members m
        WHERE m.workspace_id = app.current_workspace() AND m.user_id = who
          AND m.role = 'owner' AND m.status = 'active'
    ) AND app.group_lacks_manager(g), false)
$$;

-- From hand_over_unmanaged_groups only: the groups of the current workspace that
-- ``who`` takes part in as a member, or stopped taking part in during this
-- transaction (with the membership that ended). Each is then locked and checked
-- again, so two changes made at once cannot both miss a group left unmanaged.
CREATE FUNCTION app.groups_to_check_for_handover(who uuid) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT p.group_id
    FROM qrza.group_participants p
    WHERE pg_trigger_depth() > 0
      AND p.workspace_id = app.current_workspace()
      AND p.user_id = who AND p.participant_type = 'member'
      AND (p.status = 'active' OR p.removed_at = now())
    ORDER BY p.group_id
$$;

-- From hand_over_unmanaged_groups only: takes the group's participant lock (so
-- departures and expenses in it wait), then answers the workspace's active
-- Owner if the group still lacks a manager, else NULL.
CREATE FUNCTION app.lock_unmanaged_group(g uuid) RETURNS uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    owner_id uuid;
BEGIN
    IF pg_trigger_depth() = 0 OR NOT EXISTS (
        SELECT 1 FROM qrza.groups gr WHERE gr.id = g AND gr.workspace_id = app.current_workspace()
    ) THEN
        RETURN NULL;
    END IF;
    PERFORM app.ledger_lock('group-participants:' || g::text);
    SELECT m.user_id INTO owner_id FROM qrza.workspace_members m
    WHERE m.workspace_id = app.current_workspace() AND m.role = 'owner' AND m.status = 'active';
    IF owner_id IS NULL OR NOT app.group_lacks_manager(g) THEN
        RETURN NULL;
    END IF;
    RETURN owner_id;
END $$;
"""

DEFINER_FUNCTIONS = (
    "app.group_lacks_manager(uuid)",
    "app.is_handover_target(uuid, uuid)",
    "app.groups_to_check_for_handover(uuid)",
    "app.lock_unmanaged_group(uuid)",
)

# Runs as the caller: the one who left, or the Owner or Admin who removed
# someone or changed their role.
INVOKER_SQL = """
CREATE FUNCTION app.hand_over_unmanaged_groups() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    g uuid;
    owner_id uuid;
BEGIN
    -- qrza_app always changes a membership of the workspace in context; nothing
    -- is handed over for a change made outside it.
    IF OLD.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RETURN NULL;
    END IF;
    FOR g IN SELECT app.groups_to_check_for_handover(OLD.user_id)
    LOOP
        owner_id := app.lock_unmanaged_group(g);
        CONTINUE WHEN owner_id IS NULL;
        PERFORM set_config('qrza.handover_group', g::text, true);
        UPDATE qrza.group_participants p SET status = 'active'
        WHERE p.group_id = g AND p.user_id = owner_id AND p.status <> 'active';
        IF NOT FOUND THEN
            INSERT INTO qrza.group_participants
                (workspace_id, group_id, user_id, participant_type, added_by, joined_via)
            VALUES (OLD.workspace_id, g, owner_id, 'member', app.current_user_id(), 'direct');
        END IF;
        PERFORM set_config('qrza.handover_group', '', true);
    END LOOP;
    RETURN NULL;
END $$;
"""

INVOKER_FUNCTIONS = ("app.hand_over_unmanaged_groups()",)

# Only for the app, and only from a trigger: hand_over_unmanaged_groups.
POLICIES_SQL = """
CREATE POLICY participants_select_handover ON qrza.group_participants FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND app.is_handover_target(group_id, user_id)
    );
CREATE POLICY participants_insert_handover ON qrza.group_participants FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND status = 'active'
        AND participant_type = 'member'
        AND joined_via = 'direct'
        AND added_by = app.current_user_id()
        AND app.is_handover_target(group_id, user_id)
    );
CREATE POLICY participants_update_handover ON qrza.group_participants FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND app.is_handover_target(group_id, user_id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND status = 'active'
        AND app.is_handover_target(group_id, user_id)
    );
"""

# Named to fire after end_former_member_participations (AFTER triggers fire in
# name order), so the participations that ended with the membership are seen.
TRIGGERS_SQL = """
CREATE TRIGGER hand_over_unmanaged_groups AFTER UPDATE ON qrza.workspace_members
    FOR EACH ROW
    WHEN (OLD.status = 'active'
          AND (NEW.status IN ('left', 'removed') OR NEW.role IS DISTINCT FROM OLD.role))
    EXECUTE FUNCTION app.hand_over_unmanaged_groups();
"""

# Removing someone revokes the pending email invitations to them, no longer the
# shared link they joined through.
REVOKE_SQL = """
CREATE OR REPLACE FUNCTION app.revoke_removed_member_invitations() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    UPDATE qrza.workspace_invitations i SET status = 'revoked'
    WHERE i.workspace_id = NEW.workspace_id
      AND i.status = 'pending'
      AND i.kind = 'email'
      AND app.invitation_for_removed_member(i.id, NEW.user_id);
    RETURN NULL;
END $$;
"""

# As in 0011, for the downgrade.
PREVIOUS_REVOKE_SQL = """
CREATE OR REPLACE FUNCTION app.revoke_removed_member_invitations() RETURNS trigger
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

# 0016's guard, plus the Owner's handover participation (new, or an ended one
# made active again), archived groups included.
GUARD_PARTICIPANT_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_participant_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        -- The workspace Owner takes over a group left without a manager, from
        -- hand_over_unmanaged_groups, archived groups included.
        IF pg_trigger_depth() > 1 AND NEW.participant_type = 'member'
           AND app.is_handover_target(NEW.group_id, NEW.user_id) THEN
            NEW.joined_at := now();
            NEW.removed_at := NULL;
            RETURN NEW;
        END IF;
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        NEW.joined_at := now();
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    -- A former member's ended participation becomes external, nothing else
    -- changing, in the transaction that accepted their invitation to the group.
    IF OLD.participant_type = 'member' AND NEW.participant_type = 'external'
       AND OLD.status <> 'active' AND NEW.status = 'active'
       AND (NEW.workspace_id, NEW.group_id, NEW.user_id, NEW.joined_via, NEW.added_by,
            NEW.joined_at)
           IS NOT DISTINCT FROM
           (OLD.workspace_id, OLD.group_id, OLD.user_id, OLD.joined_via, OLD.added_by,
            OLD.joined_at)
       AND OLD.user_id = app.current_user_id()
       AND app.group_invitation_accepted_now(OLD.group_id, NULL) THEN
        IF NOT app.group_is_writable(OLD.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    IF NEW.workspace_id <> OLD.workspace_id OR NEW.group_id <> OLD.group_id
       OR NEW.user_id <> OLD.user_id OR NEW.joined_via <> OLD.joined_via
       OR NEW.added_by <> OLD.added_by OR NEW.joined_at <> OLD.joined_at
       OR NEW.participant_type <> OLD.participant_type THEN
        RAISE EXCEPTION 'participant history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- The same, for an Owner whose earlier participation in it had ended.
    IF pg_trigger_depth() > 1 AND OLD.status <> 'active' AND NEW.status = 'active'
       AND OLD.participant_type = 'member'
       AND app.is_handover_target(OLD.group_id, OLD.user_id) THEN
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    -- A participation outlived by its workspace membership ends with it, from
    -- end_former_member_participations, archived groups included.
    IF pg_trigger_depth() > 1 AND OLD.status = 'active' AND NEW.status IN ('left', 'removed')
       AND OLD.participant_type = 'member'
       AND app.membership_ended(OLD.workspace_id, OLD.user_id) THEN
        NEW.removed_at := now();
        RETURN NEW;
    END IF;
    IF NOT app.group_is_writable(OLD.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    -- removed_at is server-owned: it follows status.
    IF NEW.status = OLD.status THEN
        NEW.removed_at := OLD.removed_at;
        RETURN NEW;
    ELSIF NEW.status = 'active' THEN
        NEW.removed_at := NULL;
    ELSE
        NEW.removed_at := now();
    END IF;
    manager := app.is_group_manager(OLD.group_id);
    IF NEW.status = 'left' AND OLD.status = 'active'
       AND OLD.user_id = app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'removed' AND OLD.status = 'active'
       AND OLD.user_id <> app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'active' AND OLD.participant_type = 'member'
       AND app.is_active_member(OLD.workspace_id, OLD.user_id) THEN
        RETURN NEW;
    END IF;
    IF NEW.status = 'active' AND OLD.participant_type = 'external'
       AND OLD.user_id = app.current_user_id()
       AND app.group_invitation_accepted_now(OLD.group_id, NULL) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'not allowed to change this participant'
        USING ERRCODE = 'insufficient_privilege';
END $$;
"""

# As in 0016, for the downgrade.
PREVIOUS_GUARD_PARTICIPANT_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_participant_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        NEW.joined_at := now();
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    -- A former member's ended participation becomes external, nothing else
    -- changing, in the transaction that accepted their invitation to the group.
    IF OLD.participant_type = 'member' AND NEW.participant_type = 'external'
       AND OLD.status <> 'active' AND NEW.status = 'active'
       AND (NEW.workspace_id, NEW.group_id, NEW.user_id, NEW.joined_via, NEW.added_by,
            NEW.joined_at)
           IS NOT DISTINCT FROM
           (OLD.workspace_id, OLD.group_id, OLD.user_id, OLD.joined_via, OLD.added_by,
            OLD.joined_at)
       AND OLD.user_id = app.current_user_id()
       AND app.group_invitation_accepted_now(OLD.group_id, NULL) THEN
        IF NOT app.group_is_writable(OLD.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    IF NEW.workspace_id <> OLD.workspace_id OR NEW.group_id <> OLD.group_id
       OR NEW.user_id <> OLD.user_id OR NEW.joined_via <> OLD.joined_via
       OR NEW.added_by <> OLD.added_by OR NEW.joined_at <> OLD.joined_at
       OR NEW.participant_type <> OLD.participant_type THEN
        RAISE EXCEPTION 'participant history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- A participation outlived by its workspace membership ends with it, from
    -- end_former_member_participations, archived groups included.
    IF pg_trigger_depth() > 1 AND OLD.status = 'active' AND NEW.status IN ('left', 'removed')
       AND OLD.participant_type = 'member'
       AND app.membership_ended(OLD.workspace_id, OLD.user_id) THEN
        NEW.removed_at := now();
        RETURN NEW;
    END IF;
    IF NOT app.group_is_writable(OLD.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    -- removed_at is server-owned: it follows status.
    IF NEW.status = OLD.status THEN
        NEW.removed_at := OLD.removed_at;
        RETURN NEW;
    ELSIF NEW.status = 'active' THEN
        NEW.removed_at := NULL;
    ELSE
        NEW.removed_at := now();
    END IF;
    manager := app.is_group_manager(OLD.group_id);
    IF NEW.status = 'left' AND OLD.status = 'active'
       AND OLD.user_id = app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'removed' AND OLD.status = 'active'
       AND OLD.user_id <> app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'active' AND OLD.participant_type = 'member'
       AND app.is_active_member(OLD.workspace_id, OLD.user_id) THEN
        RETURN NEW;
    END IF;
    IF NEW.status = 'active' AND OLD.participant_type = 'external'
       AND OLD.user_id = app.current_user_id()
       AND app.group_invitation_accepted_now(OLD.group_id, NULL) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'not allowed to change this participant'
        USING ERRCODE = 'insufficient_privilege';
END $$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    # Same pattern as 0016: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(DEFINER_SQL)
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    # The policies and the guard (as the caller) call these; so do the definer
    # helpers, as qrza_policy. Grant as qrza_policy, which the owner does not inherit.
    op.execute("SET LOCAL ROLE qrza_policy")
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app, qrza_owner")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    _run(INVOKER_SQL)
    for fn in INVOKER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(GUARD_PARTICIPANT_WRITE_SQL)
    _run(REVOKE_SQL)
    _run(POLICIES_SQL)
    _run(TRIGGERS_SQL)


def downgrade() -> None:
    op.execute("DROP TRIGGER hand_over_unmanaged_groups ON qrza.workspace_members")
    for name in ("update", "insert", "select"):
        op.execute(f"DROP POLICY participants_{name}_handover ON qrza.group_participants")
    _run(PREVIOUS_REVOKE_SQL)
    _run(PREVIOUS_GUARD_PARTICIPANT_WRITE_SQL)
    for fn in (*INVOKER_FUNCTIONS, *reversed(DEFINER_FUNCTIONS)):
        op.execute(f"DROP FUNCTION {fn}")
