"""Expenses keep an archived category through later edits (#211).

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-24

Categories can now be archived. ``app.guard_revision_insert`` accepted only an
active category, so an expense whose category was archived could no longer be
edited or reversed. It now accepts an archived category for ``revision_no > 1``
when it equals ``expenses.category_id``, the category the expense has now.
Revision 1 and any switch to another category still need an active one, and the
workspace match applies in every case. Nothing else in the function changes.
The downgrade restores the 0048 body.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0051"
down_revision: str | Sequence[str] | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# As in 0048, for the downgrade.
PREVIOUS_GUARD_SQL = """
CREATE OR REPLACE FUNCTION app.guard_revision_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    exp qrza.expenses%ROWTYPE;
    lock_id uuid;
BEGIN
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = NEW.expense_id;
    IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR exp.workspace_id <> NEW.workspace_id OR NOT app.can_access_group(exp.group_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT app.group_is_writable(exp.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF exp.status = 'reversed' THEN
        RAISE EXCEPTION 'a reversed expense cannot change' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revision_no = 1 THEN
        IF EXISTS (SELECT 1 FROM qrza.expense_revisions r WHERE r.expense_id = exp.id) THEN
            RAISE EXCEPTION 'the expense already has revision 1' USING ERRCODE = 'unique_violation';
        END IF;
    ELSIF NEW.revision_no <> exp.current_revision_no + 1 THEN
        RAISE EXCEPTION 'revisions advance one at a time' USING ERRCODE = 'check_violation';
    ELSE
        -- A new revision supersedes every live debt of the expense, so no money
        -- may have moved against any of them (partly settled edits come later).
        -- Superseded debts are left out: they never change again (see 0048).
        FOR lock_id IN
            SELECT d.id FROM qrza.debts d
            WHERE d.expense_id = exp.id AND d.status <> 'superseded' ORDER BY d.id
        LOOP
            PERFORM app.ledger_lock('qrza.debt:' || lock_id::text);
        END LOOP;
        IF EXISTS (
            SELECT 1 FROM qrza.debts d
            WHERE d.expense_id = exp.id AND d.status <> 'superseded'
              AND (d.status = 'written_off' OR EXISTS (
                SELECT 1 FROM qrza.settlements s
                WHERE s.debt_id = d.id AND s.status IN ('completed', 'pending')
            ))
        ) THEN
            RAISE EXCEPTION 'settlements_exist' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.currency IS DISTINCT FROM exp.currency THEN
        RAISE EXCEPTION 'a revision keeps the expense currency' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM qrza.categories c
        WHERE c.id = NEW.category_id AND c.status = 'active'
          AND (c.workspace_id IS NULL OR c.workspace_id = NEW.workspace_id)
    ) THEN
        RAISE EXCEPTION 'unknown category' USING ERRCODE = 'foreign_key_violation';
    END IF;
    NEW.created_at := now();
    RETURN NEW;
END $$;
"""


GUARD_SQL = """
CREATE OR REPLACE FUNCTION app.guard_revision_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    exp qrza.expenses%ROWTYPE;
    lock_id uuid;
BEGIN
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = NEW.expense_id;
    IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR exp.workspace_id <> NEW.workspace_id OR NOT app.can_access_group(exp.group_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT app.group_is_writable(exp.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF exp.status = 'reversed' THEN
        RAISE EXCEPTION 'a reversed expense cannot change' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revision_no = 1 THEN
        IF EXISTS (SELECT 1 FROM qrza.expense_revisions r WHERE r.expense_id = exp.id) THEN
            RAISE EXCEPTION 'the expense already has revision 1' USING ERRCODE = 'unique_violation';
        END IF;
    ELSIF NEW.revision_no <> exp.current_revision_no + 1 THEN
        RAISE EXCEPTION 'revisions advance one at a time' USING ERRCODE = 'check_violation';
    ELSE
        -- A new revision supersedes every live debt of the expense, so no money
        -- may have moved against any of them (partly settled edits come later).
        -- Superseded debts are left out: they never change again (see 0048).
        FOR lock_id IN
            SELECT d.id FROM qrza.debts d
            WHERE d.expense_id = exp.id AND d.status <> 'superseded' ORDER BY d.id
        LOOP
            PERFORM app.ledger_lock('qrza.debt:' || lock_id::text);
        END LOOP;
        IF EXISTS (
            SELECT 1 FROM qrza.debts d
            WHERE d.expense_id = exp.id AND d.status <> 'superseded'
              AND (d.status = 'written_off' OR EXISTS (
                SELECT 1 FROM qrza.settlements s
                WHERE s.debt_id = d.id AND s.status IN ('completed', 'pending')
            ))
        ) THEN
            RAISE EXCEPTION 'settlements_exist' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.currency IS DISTINCT FROM exp.currency THEN
        RAISE EXCEPTION 'a revision keeps the expense currency' USING ERRCODE = 'check_violation';
    END IF;
    -- An archived category stays on an expense that already has it (and only
    -- there): a later revision may keep it, never switch to one.
    IF NOT EXISTS (
        SELECT 1 FROM qrza.categories c
        WHERE c.id = NEW.category_id
          AND (c.workspace_id IS NULL OR c.workspace_id = NEW.workspace_id)
          AND (c.status = 'active'
               OR (NEW.revision_no > 1 AND NEW.category_id = exp.category_id))
    ) THEN
        RAISE EXCEPTION 'unknown category' USING ERRCODE = 'foreign_key_violation';
    END IF;
    NEW.created_at := now();
    RETURN NEW;
END $$;
"""


def _replace_guard(script: str) -> None:
    """Replace guard_revision_insert as qrza_policy, its owner (same pattern as 0010)."""
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute(script)
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def upgrade() -> None:
    _replace_guard(GUARD_SQL)


def downgrade() -> None:
    _replace_guard(PREVIOUS_GUARD_SQL)
