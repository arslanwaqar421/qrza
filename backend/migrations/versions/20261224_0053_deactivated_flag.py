"""A deactivated flag other members can read.

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-24

``qrza_app`` cannot read ``users.status`` of anyone else (the column is not
granted). ``app.user_is_deactivated(uuid)`` answers only a boolean, and only for
the caller or a person who belongs to the current workspace (member of any
status, or a participant of one of its groups, external participants included);
for anyone else it is false. ``app.email_is_deactivated(citext)`` does the same
for an invitee's email, so a group invitation to a deactivated person can be
refused; it too answers true only for someone already tied to the current
workspace, and only to an Owner or Admin (as ``app.workspace_member_email``), so
it cannot be used to probe which emails are deactivated accounts. A Member who
manages a group gets the usual 201 (a deactivated account cannot accept).
No column and no data change.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0053"
down_revision: str | Sequence[str] | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FN = "app.user_is_deactivated(uuid)"
EMAIL_FN = "app.email_is_deactivated(public.citext)"

FUNCTION_SQL = """
CREATE FUNCTION app.user_is_deactivated(p_user uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT COALESCE(
        (SELECT u.status = 'deactivated' FROM qrza.users u
         WHERE u.id = p_user
           AND (
               u.id = app.current_user_id()
               OR EXISTS (SELECT 1 FROM qrza.workspace_members m
                          WHERE m.workspace_id = app.current_workspace() AND m.user_id = u.id)
               OR EXISTS (SELECT 1 FROM qrza.group_participants p
                          WHERE p.workspace_id = app.current_workspace() AND p.user_id = u.id)
           )),
        false)
$$;

CREATE FUNCTION app.email_is_deactivated(p_email public.citext) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT COALESCE(
        (SELECT app.user_is_deactivated(u.id) FROM qrza.users u
         WHERE u.email = p_email
           AND app.member_role(app.current_workspace()) IN ('owner', 'admin')),
        false)
$$
"""


def upgrade() -> None:
    # Same pattern as 0014 and 0052: qrza_policy needs CREATE on the schema only
    # to take ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    for statement in split_statements(FUNCTION_SQL):
        op.execute(statement)
    for fn in (FN, EMAIL_FN):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {EMAIL_FN}")
    op.execute(f"DROP FUNCTION {FN}")
