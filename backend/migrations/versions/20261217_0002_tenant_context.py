"""Tenant context functions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17

Row-level security policies read the caller's identity through these functions,
never through current_setting directly, so a missing or empty value is always
NULL and NULL never matches a row (SAD section 4.2).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

READERS = "qrza_app, qrza_policy, qrza_readonly"

FUNCTIONS = {
    "app.current_user_id()": """
        CREATE FUNCTION app.current_user_id() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$
    """,
    "app.current_workspace()": """
        CREATE FUNCTION app.current_workspace() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$ SELECT nullif(current_setting('app.workspace_id', true), '')::uuid $$
    """,
    "app.access_mode()": """
        CREATE FUNCTION app.access_mode() RETURNS text
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$ SELECT coalesce(nullif(current_setting('app.access_mode', true), ''), 'member') $$
    """,
    "app.oversight_on()": """
        CREATE FUNCTION app.oversight_on() RETURNS boolean
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$ SELECT coalesce(current_setting('app.oversight', true), '') = 'on' $$
    """,
}


def upgrade() -> None:
    for signature, ddl in FUNCTIONS.items():
        op.execute(ddl)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {READERS}")


def downgrade() -> None:
    for signature in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
