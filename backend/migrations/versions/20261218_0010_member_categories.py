"""Members add workspace categories; category names run to 50 characters.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-18

Until now only Owners and Admins could add a custom category. Any member who
records expenses (Owner, Admin or Member, never a Viewer) now may, still only in
the current, active workspace and as themselves. Names may be 1 to 50
characters (they were 1 to 40). Editing and archiving stay with Owners and
Admins.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = """
ALTER TABLE qrza.categories DROP CONSTRAINT categories_name_check;
ALTER TABLE qrza.categories ADD CONSTRAINT categories_name_check
    CHECK (char_length(name) BETWEEN 1 AND 50);

DROP POLICY categories_insert ON qrza.categories;
CREATE POLICY categories_insert ON qrza.categories FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND app.has_role(ARRAY['owner', 'admin', 'member'])
        AND app.workspace_is_writable(workspace_id)
    );
"""

# As in 0004. Names already longer than 40 characters stay (NOT VALID): the
# limit holds again for new and changed rows.
DOWNGRADE_SQL = """
DROP POLICY categories_insert ON qrza.categories;
CREATE POLICY categories_insert ON qrza.categories FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND app.has_role(ARRAY['owner', 'admin'])
        AND app.workspace_is_writable(workspace_id)
    );

ALTER TABLE qrza.categories DROP CONSTRAINT categories_name_check;
ALTER TABLE qrza.categories ADD CONSTRAINT categories_name_check
    CHECK (char_length(name) BETWEEN 1 AND 40) NOT VALID;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(UPGRADE_SQL)


def downgrade() -> None:
    _run(DOWNGRADE_SQL)
