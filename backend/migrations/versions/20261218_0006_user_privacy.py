"""Co-members see only each other's name, and only in the current workspace.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-18

Until now ``users_select`` showed a profile to anyone who shared any workspace
with its owner, whatever workspace the request ran in, and the app roles could
read every column but password_hash. So a co-member, even one met only in
another workspace, read the user's email, phone, status, token_version and
last_active_workspace_id (which names a workspace the reader may not be in).

Now:

- The app roles may read only ``id`` and ``display_name`` of any users row
  (column privileges hold for every row, the caller's own included).
- Another user's row is visible only while both are active members of the
  current workspace; the caller's own row is always visible.
- The caller reads their own full profile (still never password_hash) through
  ``app.current_user_profile()``, which only ever returns the caller's row.

``app.shares_workspace_with``, which answered across all workspaces, is dropped.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What any reader may see of any users row it can see.
PUBLIC_USER_COLUMNS = "id, display_name"

# What 0003 granted: every users column except password_hash.
PREVIOUS_USER_COLUMNS = (
    "id, email, email_verified_at, display_name, phone_e164, status, token_version,"
    " onboarding_completed_at, last_active_workspace_id, locale, created_at, updated_at"
)

FUNCTIONS_SQL = """
-- Both the caller and the other user are active members of the current workspace.
CREATE FUNCTION app.shares_current_workspace(other uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.member_role(app.current_workspace()) IS NOT NULL AND EXISTS (
        SELECT 1 FROM qrza.workspace_members m
        WHERE m.workspace_id = app.current_workspace()
          AND m.user_id = other AND m.status = 'active'
    )
$$;

-- The caller's own profile; nobody else's, and never the password hash.
CREATE FUNCTION app.current_user_profile()
RETURNS TABLE (
    id uuid, email public.citext, email_verified_at timestamptz, display_name text,
    phone_e164 text, status text, token_version integer,
    onboarding_completed_at timestamptz, last_active_workspace_id uuid, locale text,
    created_at timestamptz, updated_at timestamptz
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id, u.email, u.email_verified_at, u.display_name, u.phone_e164, u.status,
           u.token_version, u.onboarding_completed_at, u.last_active_workspace_id,
           u.locale, u.created_at, u.updated_at
    FROM qrza.users u
    WHERE u.id = app.current_user_id()
$$;
"""

# As in 0003, for the downgrade.
SHARES_WORKSPACE_WITH_SQL = """
CREATE FUNCTION app.shares_workspace_with(other uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1
        FROM qrza.workspace_members mine
        JOIN qrza.workspace_members theirs ON theirs.workspace_id = mine.workspace_id
        WHERE mine.user_id = app.current_user_id() AND mine.status = 'active'
          AND theirs.user_id = other AND theirs.status = 'active'
    )
$$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _hand_to_policy_role(grants: dict[str, str]) -> None:
    """Revoke from PUBLIC, grant EXECUTE as given, then make qrza_policy the owner.

    Grants made before the owner change survive it, with qrza_policy as grantor.
    """
    for fn, roles in grants.items():
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {roles}")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")


def upgrade() -> None:
    # qrza_policy needs CREATE on the schema only to take ownership.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(FUNCTIONS_SQL)
    _hand_to_policy_role(
        {
            # Policies run as the caller, and reports read users too.
            "app.shares_current_workspace(uuid)": "qrza_app, qrza_readonly",
            # Reports have no user of their own.
            "app.current_user_profile()": "qrza_app",
        }
    )
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    op.execute("DROP POLICY users_select ON qrza.users")
    op.execute(
        "CREATE POLICY users_select ON qrza.users FOR SELECT"
        " USING (id = app.current_user_id() OR app.shares_current_workspace(id))"
    )
    op.execute("DROP FUNCTION app.shares_workspace_with(uuid)")

    # Revoking the table privilege also revokes every column privilege.
    op.execute("REVOKE SELECT ON qrza.users FROM qrza_app, qrza_readonly")
    op.execute(f"GRANT SELECT ({PUBLIC_USER_COLUMNS}) ON qrza.users TO qrza_app, qrza_readonly")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON qrza.users FROM qrza_app, qrza_readonly")
    op.execute(f"GRANT SELECT ({PREVIOUS_USER_COLUMNS}) ON qrza.users TO qrza_app, qrza_readonly")

    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(SHARES_WORKSPACE_WITH_SQL)
    _hand_to_policy_role({"app.shares_workspace_with(uuid)": "qrza_app, qrza_readonly"})
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    op.execute("DROP POLICY users_select ON qrza.users")
    op.execute(
        "CREATE POLICY users_select ON qrza.users FOR SELECT"
        " USING (id = app.current_user_id() OR app.shares_workspace_with(id))"
    )
    op.execute("DROP FUNCTION app.current_user_profile()")
    op.execute("DROP FUNCTION app.shares_current_workspace(uuid)")
