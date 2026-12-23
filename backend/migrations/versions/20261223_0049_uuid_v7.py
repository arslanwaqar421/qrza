"""New ids are UUID v7 (API spec 1.2, #168).

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-23

The app makes ids with ``qrza.core.ids.uuid7``; ``app.uuid_v7()`` makes the same
kind for the columns the database fills itself. Existing rows keep their v4 ids.

``app.uuid_v7()`` takes a random v4 from ``gen_random_uuid()`` (built in, so no
extension), writes the Unix time in milliseconds over its first 48 bits and
turns its version nibble from 4 (0100) to 7 (0111). Its 74 random bits and its
variant are the v4's. It runs as the caller, like every column default, with a
fixed search_path.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0049"
down_revision: str | Sequence[str] | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FN = "app.uuid_v7()"

UUID_V7_SQL = """
CREATE FUNCTION app.uuid_v7() RETURNS uuid
LANGUAGE sql VOLATILE PARALLEL SAFE SET search_path = pg_catalog, pg_temp AS $$
    SELECT encode(
        set_bit(set_bit(
            overlay(uuid_send(gen_random_uuid())
                placing substring(int8send(floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3)
                FROM 1 FOR 6),
            52, 1), 53, 1),
        'hex')::uuid
$$
"""

# The primary keys the database fills itself (0005, 0017-0019, 0021-0023, 0040, 0041).
TABLES = (
    "qrza.debt_ledger_entries",
    "qrza.settlement_status_history",
    "qrza.notifications",
    "qrza.push_devices",
    "qrza.files",
    "qrza.expense_comments",
    "qrza.recurring_expenses",
    "qrza.report_exports",
    "qrza.audit_events",
    "qrza.payment_providers",
    "qrza.payment_accounts",
)


def upgrade() -> None:
    op.execute(UUID_V7_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FN} TO qrza_app")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT {FN}")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT gen_random_uuid()")
    op.execute(f"DROP FUNCTION {FN}")
