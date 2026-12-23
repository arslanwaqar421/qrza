"""Edits cost what the expense is now, not its whole history (#161).

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-23

Every edit supersedes the expense's live debts and writes new ones, so after E
edits with N people the expense has about E*N debts, nearly all superseded.
Two hot paths read all of them on every edit:

- ``guard_revision_insert`` took a ledger lock on every debt of the expense and
  looked for settlements and write-offs on each one;
- ``check_expense``, a per-row deferred trigger that runs about 5N times per
  edit (payers, splits, debts and their ledger entries), found the live debts
  through ``ix_debts_expense``, which covers the whole history.

Both now look only at live debts: ``guard_revision_insert`` filters on
``status <> 'superseded'``, and the partial index ``ix_debts_expense_live``
serves that filter there, in ``check_expense`` and in the service's own early
``money_has_moved`` check. An edit then costs O(N^2) in the people on the
expense, however often it was edited before.

Why leaving superseded debts out is safe: a superseded debt never changes
again, so it can never carry money that moved.

- ``guard_ledger_entry`` refuses any ledger entry on a superseded (or written
  off) debt, so it gains no settlement, write-off or second supersede entry;
- ``guard_settlement_write`` refuses a new settlement unless the debt is open or
  partly settled;
- a debt is superseded only in full and only with no completed or pending
  settlement (``guard_ledger_entry``), so none is left to complete later;
- ``guard_debt_write`` derives the status from the ledger, where a supersede
  entry wins, so a superseded debt never becomes live again.

Written-off debts are live in this sense (status ``written_off``), so the
refusal to edit after a write-off is unchanged.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0048"
down_revision: str | Sequence[str] | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# As in 0005, for the downgrade.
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
        -- A new revision supersedes every debt of the expense, so no money may
        -- have moved against any of them (partly settled edits come later).
        FOR lock_id IN
            SELECT d.id FROM qrza.debts d WHERE d.expense_id = exp.id ORDER BY d.id
        LOOP
            PERFORM app.ledger_lock('qrza.debt:' || lock_id::text);
        END LOOP;
        IF EXISTS (
            SELECT 1 FROM qrza.debts d
            WHERE d.expense_id = exp.id AND (d.status = 'written_off' OR EXISTS (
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


def _replace_guard(script: str) -> None:
    """Replace guard_revision_insert as qrza_policy, its owner (same pattern as 0010)."""
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute(script)
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_debts_expense_live ON qrza.debts (expense_id) WHERE status <> 'superseded'"
    )
    _replace_guard(GUARD_SQL)


def downgrade() -> None:
    _replace_guard(PREVIOUS_GUARD_SQL)
    op.execute("DROP INDEX qrza.ix_debts_expense_live")
