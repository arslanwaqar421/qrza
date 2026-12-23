"""Nightly ledger reconciliation (SAD 10.1, #171).

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-23

``app.ledger_mismatches(p_sample)`` recomputes, across every workspace:

- ``debt_outstanding``: each debt's outstanding amount from its ledger entries;
- ``revision_payers`` and ``revision_splits``: each revision's payer and split
  totals against its amount.

It answers one row per kind: how many rows disagree and up to ``p_sample``
(at most 100) of their ids, nothing else, so no amounts, names or other columns
leave it. It reads across workspaces, so it is a read-only SECURITY DEFINER owned
by qrza_policy, with a pinned search_path, and answers only with no user in
context (the system: the nightly task in the worker). Only qrza_app, the
worker's role, may run it; not PUBLIC and not qrza_readonly.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0050"
down_revision: str | Sequence[str] | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MISMATCHES_FN = "app.ledger_mismatches(integer)"
MISMATCHES_SQL = """
CREATE FUNCTION app.ledger_mismatches(p_sample integer)
RETURNS TABLE (kind text, mismatches bigint, sample uuid[])
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
#variable_conflict use_column
BEGIN
    IF app.current_user_id() IS NOT NULL THEN
        RETURN;
    END IF;
    RETURN QUERY
    WITH bad (kind, id) AS (
        SELECT 'debt_outstanding', d.id FROM qrza.debts d
        LEFT JOIN (
            SELECT l.debt_id, sum(l.amount) AS total
            FROM qrza.debt_ledger_entries l GROUP BY l.debt_id
        ) e ON e.debt_id = d.id
        WHERE d.outstanding_amount <> coalesce(e.total, 0)
        UNION ALL
        SELECT 'revision_payers', r.id FROM qrza.expense_revisions r
        LEFT JOIN (
            SELECT p.revision_id, sum(p.amount) AS total
            FROM qrza.expense_payers p GROUP BY p.revision_id
        ) p ON p.revision_id = r.id
        WHERE r.amount <> coalesce(p.total, 0)
        UNION ALL
        SELECT 'revision_splits', r.id FROM qrza.expense_revisions r
        LEFT JOIN (
            SELECT s.revision_id, sum(s.share_amount) AS total
            FROM qrza.expense_splits s GROUP BY s.revision_id
        ) s ON s.revision_id = r.id
        WHERE r.amount <> coalesce(s.total, 0)
    )
    SELECT b.kind, count(*),
           (array_agg(b.id ORDER BY b.id))[1:least(greatest(coalesce(p_sample, 0), 0), 100)]
    FROM bad b
    GROUP BY b.kind
    ORDER BY b.kind;
END
$$;
"""


def upgrade() -> None:
    # Same pattern as 0046: the role needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it. qrza_policy can
    # already read the ledger tables (0005).
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(MISMATCHES_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {MISMATCHES_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {MISMATCHES_FN} TO qrza_app")
    op.execute(f"ALTER FUNCTION {MISMATCHES_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {MISMATCHES_FN}")
