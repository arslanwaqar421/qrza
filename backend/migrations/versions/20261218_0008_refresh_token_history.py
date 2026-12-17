"""Remember every refresh token a session has used, not only the last one.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-18

Until now a session kept its current refresh token and the one before it
(``previous_token_hash``). A thief who rotated a stolen token twice pushed the
victim's copy out of both columns, so the victim presenting it got a plain 401
instead of revoking the family, and the thief kept the session.

Now ``auth_refresh_tokens`` keeps the hash of every token a session rotated away
(when it was issued and when it was used), for the life of the session. A hash
found there is reuse, whenever it was used, and revokes the family. The rows go
with their session (ON DELETE CASCADE), so pruning expired sessions prunes them
too; nothing deletes sessions yet, and the app role cannot.

``qrza_app`` may read and insert only rows of its own sessions (user_id is the
caller, and the composite key ties each row to a session of that same user); it
cannot update or delete them. Lookups before the user is known go through
``app.auth_session_for_refresh``, which now also searches this table.

``app.auth_user_for_login`` no longer returns email_verified_at, which sign-in
never used.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOGIN_FN = "app.auth_user_for_login(public.citext)"
REFRESH_FN = "app.auth_session_for_refresh(bytea)"

TABLE_SQL = """
ALTER TABLE qrza.auth_sessions
    ADD CONSTRAINT uq_auth_sessions_id_user_id UNIQUE (id, user_id);

CREATE TABLE qrza.auth_refresh_tokens (
    token_hash bytea PRIMARY KEY CHECK (octet_length(token_hash) = 32),
    session_id uuid NOT NULL,
    user_id uuid NOT NULL,
    created_at timestamptz NOT NULL,
    used_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_auth_refresh_tokens_session FOREIGN KEY (session_id, user_id)
        REFERENCES qrza.auth_sessions (id, user_id) ON DELETE CASCADE
);
CREATE INDEX ix_auth_refresh_tokens_session_id ON qrza.auth_refresh_tokens (session_id);
"""

FUNCTIONS_SQL = """
CREATE FUNCTION app.auth_user_for_login(p_email public.citext)
RETURNS TABLE (id uuid, password_hash text, status text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id, u.password_hash, u.status
    FROM qrza.users u
    WHERE u.email OPERATOR(public.=) p_email
$$;

-- The session a refresh token belongs to: is_current when it is the session's
-- current token, false when it is one the session already used.
CREATE FUNCTION app.auth_session_for_refresh(p_token_hash bytea)
RETURNS TABLE (
    id uuid, user_id uuid, family_id uuid, expires_at timestamptz,
    revoked_at timestamptz, is_current boolean
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT found.* FROM (
        SELECT s.id, s.user_id, s.family_id, s.expires_at, s.revoked_at, true AS is_current
        FROM qrza.auth_sessions s
        WHERE s.refresh_token_hash = p_token_hash
        UNION ALL
        SELECT s.id, s.user_id, s.family_id, s.expires_at, s.revoked_at, false
        FROM qrza.auth_refresh_tokens t
        JOIN qrza.auth_sessions s ON s.id = t.session_id
        WHERE t.token_hash = p_token_hash
    ) found
    ORDER BY found.is_current DESC
    LIMIT 1
$$;
"""

# As in 0003, for the downgrade.
PREVIOUS_FUNCTIONS_SQL = """
CREATE FUNCTION app.auth_user_for_login(p_email public.citext)
RETURNS TABLE (id uuid, password_hash text, status text, email_verified_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id, u.password_hash, u.status, u.email_verified_at
    FROM qrza.users u
    WHERE u.email OPERATOR(public.=) p_email
$$;

CREATE FUNCTION app.auth_session_for_refresh(p_token_hash bytea)
RETURNS TABLE (
    id uuid, user_id uuid, family_id uuid, expires_at timestamptz,
    revoked_at timestamptz, is_current boolean
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT s.id, s.user_id, s.family_id, s.expires_at, s.revoked_at,
           s.refresh_token_hash = p_token_hash
    FROM qrza.auth_sessions s
    WHERE s.refresh_token_hash = p_token_hash OR s.previous_token_hash = p_token_hash
    ORDER BY s.refresh_token_hash = p_token_hash DESC
    LIMIT 1
$$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _replace_lookups(script: str) -> None:
    """Drop and recreate the two sign-in lookups, then hand them to qrza_policy.

    Same pattern as 0004 to 0006: revoke from PUBLIC and grant EXECUTE to
    qrza_app before the owner change (the grants survive it, with qrza_policy as
    grantor). Reports never sign anyone in, so qrza_readonly gets neither.
    """
    op.execute(f"DROP FUNCTION {LOGIN_FN}")
    op.execute(f"DROP FUNCTION {REFRESH_FN}")
    # qrza_policy needs CREATE on the schema only to take ownership.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(script)
    for fn in (LOGIN_FN, REFRESH_FN):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def upgrade() -> None:
    _run(TABLE_SQL)

    # Carry over the one used token each session remembered. The owner is subject
    # to forced RLS like everyone else, so lift it on auth_sessions for this copy,
    # inside this transaction, and switch it on for the new table only after.
    op.execute("ALTER TABLE qrza.auth_sessions NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "INSERT INTO qrza.auth_refresh_tokens (token_hash, session_id, user_id,"
        " created_at, used_at)"
        " SELECT previous_token_hash, id, user_id, created_at, last_used_at"
        " FROM qrza.auth_sessions WHERE previous_token_hash IS NOT NULL"
    )
    op.execute("ALTER TABLE qrza.auth_sessions FORCE ROW LEVEL SECURITY")
    op.execute("DROP INDEX qrza.ix_auth_sessions_previous_token_hash")
    op.execute("ALTER TABLE qrza.auth_sessions DROP COLUMN previous_token_hash")

    op.execute("ALTER TABLE qrza.auth_refresh_tokens ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE qrza.auth_refresh_tokens FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY own_rows ON qrza.auth_refresh_tokens FOR ALL"
        " USING (user_id = app.current_user_id())"
        " WITH CHECK (user_id = app.current_user_id())"
    )
    # Insert and read only: a used token is never un-used or forgotten by the app.
    op.execute("GRANT SELECT, INSERT ON qrza.auth_refresh_tokens TO qrza_app")
    # The refresh lookup reads it with RLS bypassed. Never in reports.
    op.execute("GRANT SELECT ON qrza.auth_refresh_tokens TO qrza_policy")

    _replace_lookups(FUNCTIONS_SQL)


def downgrade() -> None:
    op.execute(
        "ALTER TABLE qrza.auth_sessions ADD COLUMN previous_token_hash bytea"
        " CHECK (octet_length(previous_token_hash) = 32)"
    )
    # Keep the most recently used token of each session, as 0003 did.
    for table in ("auth_sessions", "auth_refresh_tokens"):
        op.execute(f"ALTER TABLE qrza.{table} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "UPDATE qrza.auth_sessions s SET previous_token_hash = latest.token_hash"
        " FROM (SELECT DISTINCT ON (session_id) session_id, token_hash"
        "       FROM qrza.auth_refresh_tokens ORDER BY session_id, used_at DESC) latest"
        " WHERE latest.session_id = s.id"
    )
    op.execute("ALTER TABLE qrza.auth_sessions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE INDEX ix_auth_sessions_previous_token_hash"
        " ON qrza.auth_sessions (previous_token_hash) WHERE previous_token_hash IS NOT NULL"
    )

    _replace_lookups(PREVIOUS_FUNCTIONS_SQL)

    op.execute("DROP TABLE qrza.auth_refresh_tokens")
    op.execute("ALTER TABLE qrza.auth_sessions DROP CONSTRAINT uq_auth_sessions_id_user_id")
