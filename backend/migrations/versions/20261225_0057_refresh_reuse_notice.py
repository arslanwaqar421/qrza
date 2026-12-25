"""Tell people when a sign-in of theirs may have been stolen.

Revision ID: 0057
Revises: 0056
Create Date: 2026-12-25

A refresh token used twice ends its session (``revoked_reason`` ``reuse_detected``),
because one of the two users may be a thief (API spec, "Refresh"). The person was
signed out without being told why. ``notify_refresh_reuse`` (AFTER UPDATE on
auth_sessions, as the caller) now gives them a mandatory ``security`` notification,
the same way ``notify_password_changed`` does (0026). It names no device, address or
token.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0057"
down_revision: str | Sequence[str] | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOTICE_SQL = """
CREATE FUNCTION app.notify_refresh_reuse() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.user_id IS DISTINCT FROM app.current_user_id() THEN
        RETURN NULL;
    END IF;
    PERFORM set_config('qrza.security_notice_for', NEW.user_id::text, true);
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body)
    VALUES (NEW.user_id, NULL, 'security', 'We signed out one of your devices',
            'An old sign-in of yours was used again, which can mean someone copied it, so'
            || ' QRZA ended that session. If you do not recognise this, change your'
            || ' password and sign out of your other devices.');
    PERFORM set_config('qrza.security_notice_for', '', true);
    RETURN NULL;
END $$;

CREATE TRIGGER notify_refresh_reuse AFTER UPDATE OF revoked_at ON qrza.auth_sessions
    FOR EACH ROW
    WHEN (OLD.revoked_at IS NULL AND NEW.revoked_reason = 'reuse_detected')
    EXECUTE FUNCTION app.notify_refresh_reuse();
"""


def upgrade() -> None:
    for statement in split_statements(NOTICE_SQL):
        op.execute(statement)
    op.execute("REVOKE ALL ON FUNCTION app.notify_refresh_reuse() FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP TRIGGER notify_refresh_reuse ON qrza.auth_sessions")
    op.execute("DROP FUNCTION app.notify_refresh_reuse()")
