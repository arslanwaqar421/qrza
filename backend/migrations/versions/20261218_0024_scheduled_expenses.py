"""Scheduled one-off expenses: recurring expenses with the rule ``once``.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-18

A ``once`` template posts a single expense on ``start_date`` and then ends, as
the scheduler ends any template past its last occurrence. It has no interval
beyond 1, no end date and no skipped dates (``ck_recurring_expenses_once``): to
drop it, end it. Everything else (row-level security, the guard, the caps of
50 per group and 10 per creator in a group) is as in 0022, unchanged.

Downgrade: a ``once`` template means the same as ``daily`` every 1 day ending
on its start date, so it becomes that. Forced row-level security binds the
owner too, and the guard refuses changes outside a user's context, so both are
lifted for that one statement, inside this transaction.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULE_CHECK = "recurring_expenses_rule_check"
ONCE_CHECK = "ck_recurring_expenses_once"
TABLE = "qrza.recurring_expenses"


def _rules(allowed: str) -> None:
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {RULE_CHECK}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {RULE_CHECK} CHECK (rule IN ({allowed}))")


def upgrade() -> None:
    _rules("'once', 'daily', 'weekly', 'monthly', 'yearly'")
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT {ONCE_CHECK} CHECK ("
        " rule <> 'once'"
        " OR (interval_count = 1 AND end_date IS NULL AND cardinality(skipped_dates) = 0))"
    )


def downgrade() -> None:
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {ONCE_CHECK}")
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} DISABLE TRIGGER guard_recurring_expense")
    op.execute(f"UPDATE {TABLE} SET rule = 'daily', end_date = start_date WHERE rule = 'once'")  # noqa: S608
    op.execute(f"ALTER TABLE {TABLE} ENABLE TRIGGER guard_recurring_expense")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    _rules("'daily', 'weekly', 'monthly', 'yearly'")
