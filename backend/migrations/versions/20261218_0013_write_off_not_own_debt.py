"""The Owner does not write off a debt they owe.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-18

- ``debt_ledger_entries_insert`` also requires, for a ``write_off`` entry, that
  the caller is not the debt's debtor: a write-off by the debtor would cancel
  money owed to someone else without their consent. Writing off a debt owed to
  the Owner, or between two other people, stays allowed. Every other condition
  is as in 0005.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = """
DROP POLICY debt_ledger_entries_insert ON qrza.debt_ledger_entries;
CREATE POLICY debt_ledger_entries_insert ON qrza.debt_ledger_entries FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND actor_user_id = app.current_user_id()
        AND EXISTS (SELECT 1 FROM qrza.debts d WHERE d.id = debt_id)
        AND (
            (entry_type IN ('origination', 'settlement') AND pg_trigger_depth() > 0)
            OR (entry_type = 'write_off' AND app.has_role(ARRAY['owner'])
                AND EXISTS (
                    SELECT 1 FROM qrza.debts d
                    WHERE d.id = debt_id
                      AND d.debtor_user_id <> app.current_user_id()
                ))
            OR (entry_type = 'supersede'
                AND EXISTS (
                    SELECT 1 FROM qrza.expense_adjustments a
                    WHERE a.id = expense_adjustment_id
                      AND a.created_by = app.current_user_id()
                ))
        )
    );
"""

# As in 0005.
DOWNGRADE_SQL = """
DROP POLICY debt_ledger_entries_insert ON qrza.debt_ledger_entries;
CREATE POLICY debt_ledger_entries_insert ON qrza.debt_ledger_entries FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND actor_user_id = app.current_user_id()
        AND EXISTS (SELECT 1 FROM qrza.debts d WHERE d.id = debt_id)
        AND (
            (entry_type IN ('origination', 'settlement') AND pg_trigger_depth() > 0)
            OR (entry_type = 'write_off' AND app.has_role(ARRAY['owner']))
            OR (entry_type = 'supersede'
                AND EXISTS (
                    SELECT 1 FROM qrza.expense_adjustments a
                    WHERE a.id = expense_adjustment_id
                      AND a.created_by = app.current_user_id()
                ))
        )
    );
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(UPGRADE_SQL)


def downgrade() -> None:
    _run(DOWNGRADE_SQL)
