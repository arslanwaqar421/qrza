"""Members add workspace categories; group managers, departures and locks tightened.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-18

Categories:

- Any member who records expenses (Owner, Admin or Member, never a Viewer) may
  add a custom category, still only in the current, active workspace and as
  themselves. Editing and archiving stay with Owners and Admins.
- Names may be 1 to 50 characters (they were 1 to 40). ``guard_category_write``
  stores them NFKC-normalised with runs of space collapsed and trimmed, and
  refuses a workspace name that matches a system category. The unique index
  compares lower(normalize(name, NFKC)), so look-alikes cannot race past it.

Groups:

- ``is_group_manager``: the creator manages a group only while they may still
  record expenses (Owner, Admin or Member); a creator demoted to Viewer does not.
- ``group_profiles`` names only participants who are still active workspace
  members (external participants have no membership to lose).
- ``end_former_member_participations``: when someone leaves or is removed from
  the workspace, their member participations end in the same statement,
  archived groups included, so rejoining the workspace brings back no group.
  It runs as the caller; ``participants_*_ended`` let it reach those rows, only
  from a trigger and only once the membership has ended.
- ``guard_participant_balance`` takes a per-group lock (``group-participants:``)
  before it looks for open debts, and so do ``guard_revision_part`` and
  ``guard_debt_write`` before they check that everyone on an expense is still in
  the group: a departure and an expense in one group are serialised. It also
  refuses ending the last manager's participation (``last_manager``) and a
  Member manager (the creator) removing an Owner or Admin.
- ``guard_group_archive``: a group with open debts cannot be archived
  (``open_balances``), under the same lock.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORIES_SQL = """
ALTER TABLE qrza.categories DROP CONSTRAINT categories_name_check;
ALTER TABLE qrza.categories ADD CONSTRAINT categories_name_check
    CHECK (char_length(name) BETWEEN 1 AND 50);

DROP INDEX qrza.uq_categories_active_name;
CREATE UNIQUE INDEX uq_categories_active_name ON qrza.categories (
    coalesce(workspace_id, '00000000-0000-0000-0000-000000000000'::uuid),
    lower(normalize(name, NFKC))
) WHERE status = 'active';

DROP POLICY categories_insert ON qrza.categories;
CREATE POLICY categories_insert ON qrza.categories FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND app.has_role(ARRAY['owner', 'admin', 'member'])
        AND app.workspace_is_writable(workspace_id)
    );
"""

# Replaced in place as qrza_policy, which owns them: grants and owner stay.
REPLACED_DEFINER_SQL = """
CREATE OR REPLACE FUNCTION app.is_group_manager(g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.is_group_participant(g) AND EXISTS (
        SELECT 1 FROM qrza.groups gr
        WHERE gr.id = g
          AND (app.member_role(gr.workspace_id) IN ('owner', 'admin')
               OR (gr.created_by = app.current_user_id()
                   AND app.member_role(gr.workspace_id) = 'member'))
    )
$$;

CREATE OR REPLACE FUNCTION app.group_profiles(g uuid)
RETURNS TABLE (user_id uuid, display_name text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id, u.display_name
    FROM qrza.group_participants p
    JOIN qrza.groups gr ON gr.id = p.group_id
    JOIN qrza.users u ON u.id = p.user_id
    WHERE p.group_id = g
      AND p.status = 'active'
      AND gr.workspace_id = app.current_workspace()
      AND (p.participant_type = 'external' OR EXISTS (
          SELECT 1 FROM qrza.workspace_members m
          WHERE m.workspace_id = p.workspace_id AND m.user_id = p.user_id
            AND m.status = 'active'
      ))
      AND app.can_access_group(g)
$$;

-- Ending a participation: serialised per group with expenses and with other
-- departures, so the reads after the lock are current (read committed).
CREATE OR REPLACE FUNCTION app.guard_participant_balance() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    target_role text;
    creator uuid;
BEGIN
    IF NOT (OLD.status = 'active' AND NEW.status <> 'active') THEN
        RETURN NEW;
    END IF;
    PERFORM app.ledger_lock('group-participants:' || OLD.group_id::text);
    SELECT m.role INTO target_role FROM qrza.workspace_members m
    WHERE m.workspace_id = OLD.workspace_id AND m.user_id = OLD.user_id AND m.status = 'active';
    SELECT gr.created_by INTO creator FROM qrza.groups gr WHERE gr.id = OLD.group_id;
    -- A Member who manages the group as its creator cannot remove an Owner or Admin.
    IF NEW.status = 'removed' AND target_role IN ('owner', 'admin')
       AND coalesce(app.member_role(OLD.workspace_id), '') NOT IN ('owner', 'admin') THEN
        RAISE EXCEPTION 'not allowed to remove this participant'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF EXISTS (
        SELECT 1 FROM qrza.debts d
        WHERE d.group_id = OLD.group_id
          AND OLD.user_id IN (d.debtor_user_id, d.creditor_user_id)
          AND d.status IN ('open', 'partially_settled')
    ) THEN
        RAISE EXCEPTION 'open_balances: settle or write off balances first'
            USING ERRCODE = 'check_violation';
    END IF;
    -- Someone who is no longer a workspace member manages nothing, so their
    -- participations end with their membership whatever this says.
    IF (target_role IN ('owner', 'admin') OR (target_role = 'member' AND creator = OLD.user_id))
       AND NOT EXISTS (
           SELECT 1 FROM qrza.group_participants p
           JOIN qrza.workspace_members m ON m.workspace_id = p.workspace_id
            AND m.user_id = p.user_id AND m.status = 'active'
           WHERE p.group_id = OLD.group_id AND p.user_id <> OLD.user_id AND p.status = 'active'
             AND (m.role IN ('owner', 'admin') OR (m.role = 'member' AND p.user_id = creator))
       ) THEN
        RAISE EXCEPTION 'last_manager: the group needs another manager first'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- Payers and splits: written with their revision, for people in the group.
CREATE OR REPLACE FUNCTION app.guard_revision_part() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    rev qrza.expense_revisions%ROWTYPE;
    exp qrza.expenses%ROWTYPE;
BEGIN
    SELECT * INTO rev FROM qrza.expense_revisions r WHERE r.id = NEW.revision_id;
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = rev.expense_id;
    IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR rev.workspace_id <> NEW.workspace_id OR NOT app.can_access_group(exp.group_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF rev.created_at <> now() THEN
        RAISE EXCEPTION 'payers and splits are written with their revision'
            USING ERRCODE = 'check_violation';
    END IF;
    -- Serialised with departures and archiving (guard_participant_balance,
    -- guard_group_archive): the checks below read current rows.
    PERFORM app.ledger_lock('group-participants:' || exp.group_id::text);
    IF NOT app.group_is_writable(exp.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT app.is_active_participant(exp.group_id, NEW.user_id) THEN
        RAISE EXCEPTION 'everyone on an expense must be in its group'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- L4 and L5: a debt's amounts and status always follow its ledger.
CREATE OR REPLACE FUNCTION app.guard_debt_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    rev qrza.expense_revisions%ROWTYPE;
    exp qrza.expenses%ROWTYPE;
    total numeric(18, 2);
    originated boolean;
    superseded boolean;
    written_off boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT * INTO exp FROM qrza.expenses e WHERE e.id = NEW.expense_id;
        SELECT * INTO rev FROM qrza.expense_revisions r WHERE r.id = NEW.origin_revision_id;
        IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
           OR exp.workspace_id <> NEW.workspace_id OR exp.group_id <> NEW.group_id
           OR NOT app.can_access_group(exp.group_id)
           OR rev.expense_id IS DISTINCT FROM exp.id THEN
            RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
        END IF;
        -- Serialised with departures and archiving, as in guard_revision_part.
        PERFORM app.ledger_lock('group-participants:' || NEW.group_id::text);
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        IF rev.created_at <> now() THEN
            RAISE EXCEPTION 'debts are written with their revision'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.currency IS DISTINCT FROM exp.currency THEN
            RAISE EXCEPTION 'a debt keeps the expense currency' USING ERRCODE = 'check_violation';
        END IF;
        IF NOT app.is_active_participant(exp.group_id, NEW.debtor_user_id)
           OR NOT app.is_active_participant(exp.group_id, NEW.creditor_user_id) THEN
            RAISE EXCEPTION 'everyone on an expense must be in its group'
                USING ERRCODE = 'check_violation';
        END IF;
        NEW.current_amount := NEW.original_amount;
        NEW.outstanding_amount := 0;
        NEW.status := 'open';
        NEW.settled_at := NULL;
        NEW.created_at := now();
        NEW.updated_at := now();
        RETURN NEW;
    END IF;

    -- Only the ledger recompute below reaches here (see the debts_update policy).
    IF NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF (NEW.id, NEW.workspace_id, NEW.group_id, NEW.expense_id, NEW.origin_revision_id,
        NEW.debtor_user_id, NEW.creditor_user_id, NEW.currency, NEW.original_amount,
        NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.group_id, OLD.expense_id, OLD.origin_revision_id,
        OLD.debtor_user_id, OLD.creditor_user_id, OLD.currency, OLD.original_amount,
        OLD.created_at) THEN
        RAISE EXCEPTION 'debt identity cannot be changed' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT coalesce(sum(l.amount), 0),
           bool_or(l.entry_type = 'origination'),
           bool_or(l.entry_type = 'supersede'),
           bool_or(l.entry_type = 'write_off')
      INTO total, originated, superseded, written_off
      FROM qrza.debt_ledger_entries l WHERE l.debt_id = OLD.id;
    NEW.outstanding_amount := total;
    NEW.current_amount := OLD.original_amount;
    NEW.status := CASE
        WHEN superseded THEN 'superseded'
        WHEN written_off THEN 'written_off'
        WHEN coalesce(originated, false) AND total = 0 THEN 'settled'
        WHEN total < NEW.current_amount THEN 'partially_settled'
        ELSE 'open' END;
    NEW.settled_at := CASE WHEN NEW.status = 'settled'
                           THEN coalesce(OLD.settled_at, now()) END;
    NEW.updated_at := now();
    RETURN NEW;
END $$;
"""

# New read-only functions, owned by qrza_policy like the others.
NEW_DEFINER_SQL = """
-- True when someone's membership of the current workspace has ended (left or
-- removed) and the caller is that person or one of its Owners or Admins: what
-- end_former_member_participations needs to reach their participations.
CREATE FUNCTION app.membership_ended(ws uuid, who uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce(
        ws = app.current_workspace()
        AND (who = app.current_user_id() OR app.member_role(ws) IN ('owner', 'admin'))
        AND EXISTS (
            SELECT 1 FROM qrza.workspace_members m
            WHERE m.workspace_id = ws AND m.user_id = who AND m.status IN ('left', 'removed')
        ),
        false)
$$;

-- A group with open debts cannot be archived; serialised with expenses.
CREATE FUNCTION app.guard_group_archive() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM app.ledger_lock('group-participants:' || OLD.id::text);
    IF EXISTS (
        SELECT 1 FROM qrza.debts d
        WHERE d.group_id = OLD.id AND d.status IN ('open', 'partially_settled')
    ) THEN
        RAISE EXCEPTION 'open_balances: settle or write off balances first'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

NEW_DEFINER_FUNCTIONS = {
    # function: roles that may execute it (besides qrza_owner).
    "app.membership_ended(uuid, uuid)": "qrza_app",
    "app.guard_group_archive()": None,
}

# Run as the caller.
INVOKER_SQL = """
-- When a membership ends, its member participations in the workspace's groups
-- end with it (the same status), in group order so that concurrent departures
-- take the per-group locks in one order. guard_participant_balance still
-- refuses while the person owes or is owed (guard_member_state refuses first).
CREATE FUNCTION app.end_former_member_participations() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    g uuid;
BEGIN
    IF OLD.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    FOR g IN
        SELECT p.group_id FROM qrza.group_participants p
        WHERE p.workspace_id = OLD.workspace_id AND p.user_id = OLD.user_id
          AND p.status = 'active' AND p.participant_type = 'member'
        ORDER BY p.group_id
    LOOP
        UPDATE qrza.group_participants p SET status = NEW.status
        WHERE p.group_id = g AND p.user_id = OLD.user_id AND p.status = 'active';
    END LOOP;
    RETURN NULL;
END $$;
"""

INVOKER_FUNCTIONS = ("app.end_former_member_participations()",)

GUARD_PARTICIPANT_WRITE_SQL = """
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
    RAISE EXCEPTION 'not allowed to change this participant'
        USING ERRCODE = 'insufficient_privilege';
END $$;
"""

GUARD_CATEGORY_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_category_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.name IS DISTINCT FROM OLD.name THEN
        NEW.name := btrim(regexp_replace(normalize(NEW.name, NFKC), '[[:space:]]+', ' ', 'g'));
        -- A workspace category may not look like a system one either.
        IF NEW.workspace_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM qrza.categories c
            WHERE c.workspace_id IS NULL AND c.status = 'active'
              AND lower(normalize(c.name, NFKC)) = lower(normalize(NEW.name, NFKC))
        ) THEN
            RAISE EXCEPTION 'a category with this name already exists'
                USING ERRCODE = 'unique_violation', CONSTRAINT = 'uq_categories_active_name';
        END IF;
    END IF;
    IF TG_OP = 'INSERT' THEN
        NEW.created_at := now();
        NEW.updated_at := now();
        NEW.version := 1;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'category identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.version := OLD.version + 1;
    RETURN NEW;
END $$;
"""

TRIGGERS_SQL = """
CREATE TRIGGER end_former_member_participations AFTER UPDATE ON qrza.workspace_members
    FOR EACH ROW
    WHEN (OLD.status = 'active' AND NEW.status IN ('left', 'removed'))
    EXECUTE FUNCTION app.end_former_member_participations();
CREATE TRIGGER guard_group_archive BEFORE UPDATE ON qrza.groups
    FOR EACH ROW
    WHEN (OLD.status = 'active' AND NEW.status = 'archived')
    EXECUTE FUNCTION app.guard_group_archive();
"""

# Only for the app, and only from a trigger: end_former_member_participations.
POLICIES_SQL = """
CREATE POLICY participants_select_ended ON qrza.group_participants FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND app.membership_ended(workspace_id, user_id)
    );
CREATE POLICY participants_update_ended ON qrza.group_participants FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND app.membership_ended(workspace_id, user_id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND status IN ('left', 'removed')
        AND app.membership_ended(workspace_id, user_id)
    );
"""

# ---------------------------------------------------------------- downgrade

# As in 0004 and 0005.
PREVIOUS_DEFINER_SQL = """
CREATE OR REPLACE FUNCTION app.is_group_manager(g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.is_group_participant(g) AND EXISTS (
        SELECT 1 FROM qrza.groups gr
        WHERE gr.id = g
          AND ((gr.created_by = app.current_user_id()
                AND app.member_role(gr.workspace_id) IS NOT NULL)
               OR app.member_role(gr.workspace_id) IN ('owner', 'admin'))
    )
$$;

CREATE OR REPLACE FUNCTION app.group_profiles(g uuid)
RETURNS TABLE (user_id uuid, display_name text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id, u.display_name
    FROM qrza.group_participants p
    JOIN qrza.groups gr ON gr.id = p.group_id
    JOIN qrza.users u ON u.id = p.user_id
    WHERE p.group_id = g
      AND p.status = 'active'
      AND gr.workspace_id = app.current_workspace()
      AND app.can_access_group(g)
$$;

CREATE OR REPLACE FUNCTION app.guard_participant_balance() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF OLD.status = 'active' AND NEW.status <> 'active' AND EXISTS (
        SELECT 1 FROM qrza.debts d
        WHERE d.group_id = OLD.group_id
          AND OLD.user_id IN (d.debtor_user_id, d.creditor_user_id)
          AND d.status IN ('open', 'partially_settled')
    ) THEN
        RAISE EXCEPTION 'open_balances: settle or write off balances first'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.guard_revision_part() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    rev qrza.expense_revisions%ROWTYPE;
    exp qrza.expenses%ROWTYPE;
BEGIN
    SELECT * INTO rev FROM qrza.expense_revisions r WHERE r.id = NEW.revision_id;
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = rev.expense_id;
    IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR rev.workspace_id <> NEW.workspace_id OR NOT app.can_access_group(exp.group_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF rev.created_at <> now() THEN
        RAISE EXCEPTION 'payers and splits are written with their revision'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT app.is_active_participant(exp.group_id, NEW.user_id) THEN
        RAISE EXCEPTION 'everyone on an expense must be in its group'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.guard_debt_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    rev qrza.expense_revisions%ROWTYPE;
    exp qrza.expenses%ROWTYPE;
    total numeric(18, 2);
    originated boolean;
    superseded boolean;
    written_off boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT * INTO exp FROM qrza.expenses e WHERE e.id = NEW.expense_id;
        SELECT * INTO rev FROM qrza.expense_revisions r WHERE r.id = NEW.origin_revision_id;
        IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
           OR exp.workspace_id <> NEW.workspace_id OR exp.group_id <> NEW.group_id
           OR NOT app.can_access_group(exp.group_id)
           OR rev.expense_id IS DISTINCT FROM exp.id THEN
            RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
        END IF;
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        IF rev.created_at <> now() THEN
            RAISE EXCEPTION 'debts are written with their revision'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.currency IS DISTINCT FROM exp.currency THEN
            RAISE EXCEPTION 'a debt keeps the expense currency' USING ERRCODE = 'check_violation';
        END IF;
        IF NOT app.is_active_participant(exp.group_id, NEW.debtor_user_id)
           OR NOT app.is_active_participant(exp.group_id, NEW.creditor_user_id) THEN
            RAISE EXCEPTION 'everyone on an expense must be in its group'
                USING ERRCODE = 'check_violation';
        END IF;
        NEW.current_amount := NEW.original_amount;
        NEW.outstanding_amount := 0;
        NEW.status := 'open';
        NEW.settled_at := NULL;
        NEW.created_at := now();
        NEW.updated_at := now();
        RETURN NEW;
    END IF;

    -- Only the ledger recompute below reaches here (see the debts_update policy).
    IF NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF (NEW.id, NEW.workspace_id, NEW.group_id, NEW.expense_id, NEW.origin_revision_id,
        NEW.debtor_user_id, NEW.creditor_user_id, NEW.currency, NEW.original_amount,
        NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.group_id, OLD.expense_id, OLD.origin_revision_id,
        OLD.debtor_user_id, OLD.creditor_user_id, OLD.currency, OLD.original_amount,
        OLD.created_at) THEN
        RAISE EXCEPTION 'debt identity cannot be changed' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT coalesce(sum(l.amount), 0),
           bool_or(l.entry_type = 'origination'),
           bool_or(l.entry_type = 'supersede'),
           bool_or(l.entry_type = 'write_off')
      INTO total, originated, superseded, written_off
      FROM qrza.debt_ledger_entries l WHERE l.debt_id = OLD.id;
    NEW.outstanding_amount := total;
    NEW.current_amount := OLD.original_amount;
    NEW.status := CASE
        WHEN superseded THEN 'superseded'
        WHEN written_off THEN 'written_off'
        WHEN coalesce(originated, false) AND total = 0 THEN 'settled'
        WHEN total < NEW.current_amount THEN 'partially_settled'
        ELSE 'open' END;
    NEW.settled_at := CASE WHEN NEW.status = 'settled'
                           THEN coalesce(OLD.settled_at, now()) END;
    NEW.updated_at := now();
    RETURN NEW;
END $$;
"""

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
    IF NEW.workspace_id <> OLD.workspace_id OR NEW.group_id <> OLD.group_id
       OR NEW.user_id <> OLD.user_id OR NEW.joined_via <> OLD.joined_via
       OR NEW.added_by <> OLD.added_by OR NEW.joined_at <> OLD.joined_at
       OR NEW.participant_type <> OLD.participant_type THEN
        RAISE EXCEPTION 'participant history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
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
    RAISE EXCEPTION 'not allowed to change this participant'
        USING ERRCODE = 'insufficient_privilege';
END $$;
"""

PREVIOUS_GUARD_CATEGORY_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_category_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.created_at := now();
        NEW.updated_at := now();
        NEW.version := 1;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'category identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.version := OLD.version + 1;
    RETURN NEW;
END $$;
"""

# As in 0004. Names already longer than 40 characters stay (NOT VALID): the
# limit holds again for new and changed rows.
PREVIOUS_CATEGORIES_SQL = """
DROP POLICY categories_insert ON qrza.categories;
CREATE POLICY categories_insert ON qrza.categories FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND app.has_role(ARRAY['owner', 'admin'])
        AND app.workspace_is_writable(workspace_id)
    );

DROP INDEX qrza.uq_categories_active_name;
CREATE UNIQUE INDEX uq_categories_active_name ON qrza.categories (
    coalesce(workspace_id, '00000000-0000-0000-0000-000000000000'::uuid), lower(name)
) WHERE status = 'active';

ALTER TABLE qrza.categories DROP CONSTRAINT categories_name_check;
ALTER TABLE qrza.categories ADD CONSTRAINT categories_name_check
    CHECK (char_length(name) BETWEEN 1 AND 40) NOT VALID;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _as_policy_role(script: str) -> None:
    """Replace functions qrza_policy owns, as qrza_policy (only an owner may)."""
    op.execute("SET LOCAL ROLE qrza_policy")
    _run(script)
    op.execute("SET LOCAL ROLE qrza_owner")


def upgrade() -> None:
    _run(CATEGORIES_SQL)
    _run(GUARD_CATEGORY_WRITE_SQL)

    # Same pattern as 0003 to 0009: qrza_policy needs CREATE on the schema only
    # to own and replace functions; grants made before the owner change survive.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _as_policy_role(REPLACED_DEFINER_SQL)
    _run(NEW_DEFINER_SQL)
    for fn, roles in NEW_DEFINER_FUNCTIONS.items():
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        if roles:
            op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {roles}")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    # The table owner needs EXECUTE to attach the trigger, and the guards that
    # call the helper run as the caller, owner included. qrza_owner doesn't
    # inherit qrza_policy's rights, so grant as qrza_policy.
    op.execute("SET LOCAL ROLE qrza_policy")
    for fn in NEW_DEFINER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_owner")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    _run(INVOKER_SQL)
    for fn in INVOKER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(GUARD_PARTICIPANT_WRITE_SQL)
    _run(TRIGGERS_SQL)
    _run(POLICIES_SQL)


def downgrade() -> None:
    op.execute("DROP POLICY participants_update_ended ON qrza.group_participants")
    op.execute("DROP POLICY participants_select_ended ON qrza.group_participants")
    op.execute("DROP TRIGGER guard_group_archive ON qrza.groups")
    op.execute("DROP TRIGGER end_former_member_participations ON qrza.workspace_members")
    _run(PREVIOUS_GUARD_PARTICIPANT_WRITE_SQL)
    for fn in INVOKER_FUNCTIONS:
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _as_policy_role(PREVIOUS_DEFINER_SQL)
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    for fn in NEW_DEFINER_FUNCTIONS:
        op.execute(f"DROP FUNCTION {fn}")
    _run(PREVIOUS_GUARD_CATEGORY_WRITE_SQL)
    _run(PREVIOUS_CATEGORIES_SQL)
