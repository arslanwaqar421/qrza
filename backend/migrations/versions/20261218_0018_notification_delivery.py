"""Push devices, and handing new notifications to the worker for push and email.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-18

``push_devices`` holds each user's Expo push tokens. qrza_app deletes nothing,
so a removed device keeps its row with the token cleared (``removed_at`` set).
A token is unique among live devices: when another account registers it (a
device signed in to a new account), its row moves to that account. The
registering transaction presents the token in ``app.push_token`` (transaction
local); only then do the policies show and let it take over the one row with
that exact token. Nothing else about other users' devices is visible.
Revoking a sign-in (``auth_sessions.revoked_at``) removes the devices it
registered, in the same transaction, as the caller, and a device gets pushes
only while that sign-in is live (not revoked, not expired). A user's removed
rows are reused when they register a new token, so their row count stays
bounded.

Delivery: a notification records who caused it (``actor_user_id``, from the
tenant context). ``notifications_select_caused`` lets the actor see the rows
they caused in this transaction only (``created_at = now()``, which no later
transaction matches). Before committing, the API calls
``app.notifications_caused()``, which fires the deferred ``notify_expense``
trigger and returns the ids and recipients of those rows; after the commit it
queues one delivery task per id. The worker reads each as its recipient.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_SQL = r"""
CREATE TABLE qrza.push_devices (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    session_id uuid NOT NULL,
    expo_push_token text UNIQUE
        CHECK (expo_push_token ~ '^Expo(nent)?PushToken\[[A-Za-z0-9_-]{1,128}\]$'),
    platform text NOT NULL CHECK (platform IN ('ios', 'android')),
    app_version text NOT NULL CHECK (app_version ~ '^[0-9A-Za-z][0-9A-Za-z.+_-]{0,31}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz,
    CONSTRAINT ck_push_devices_removed CHECK ((removed_at IS NULL) = (expo_push_token IS NOT NULL)),
    -- The sign-in that registered the device, always one of the same user's.
    CONSTRAINT fk_push_devices_session FOREIGN KEY (session_id, user_id)
        REFERENCES qrza.auth_sessions (id, user_id)
);
CREATE INDEX ix_push_devices_user ON qrza.push_devices (user_id, updated_at DESC)
    WHERE removed_at IS NULL;
CREATE INDEX ix_push_devices_session ON qrza.push_devices (session_id)
    WHERE removed_at IS NULL;

ALTER TABLE qrza.notifications ADD COLUMN actor_user_id uuid REFERENCES qrza.users (id);
ALTER TABLE qrza.notifications ALTER COLUMN actor_user_id SET DEFAULT app.current_user_id();
CREATE INDEX ix_notifications_actor_created ON qrza.notifications (actor_user_id, created_at)
    WHERE actor_user_id IS NOT NULL;
"""

FUNCTIONS_SQL = """
-- The push token the caller presented, for this transaction only.
CREATE FUNCTION app.presented_push_token() RETURNS text
LANGUAGE sql STABLE PARALLEL SAFE SET search_path = pg_catalog AS $$
    SELECT nullif(current_setting('app.push_token', true), '')
$$;

-- Runs as the caller, last before COMMIT: the notifications this transaction
-- caused (none unless it wrote something), after firing the deferred trigger.
CREATE FUNCTION app.notifications_caused()
RETURNS TABLE (notification_id uuid, recipient_id uuid)
LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog AS $$
BEGIN
    IF pg_current_xact_id_if_assigned() IS NULL OR app.current_user_id() IS NULL THEN
        RETURN;
    END IF;
    SET CONSTRAINTS qrza.notify_expense IMMEDIATE;
    RETURN QUERY
        SELECT n.id, n.user_id FROM qrza.notifications n
        WHERE n.actor_user_id = app.current_user_id() AND n.created_at = now();
END $$;

-- Runs as the caller: a revoked sign-in's devices stop getting pushes.
CREATE FUNCTION app.remove_session_push_devices() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    UPDATE qrza.push_devices
    SET expo_push_token = NULL, removed_at = now(), updated_at = now()
    WHERE session_id = NEW.id AND removed_at IS NULL;
    RETURN NULL;
END $$;

CREATE TRIGGER remove_push_devices AFTER UPDATE OF revoked_at ON qrza.auth_sessions
    FOR EACH ROW WHEN (OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL)
    EXECUTE FUNCTION app.remove_session_push_devices();
"""

POLICIES_SQL = """
CREATE POLICY push_devices_select ON qrza.push_devices FOR SELECT TO qrza_app
    USING (
        user_id = app.current_user_id()
        OR (app.current_user_id() IS NOT NULL AND expo_push_token = app.presented_push_token())
    );
CREATE POLICY push_devices_insert ON qrza.push_devices FOR INSERT TO qrza_app
    WITH CHECK (user_id = app.current_user_id());
CREATE POLICY push_devices_update ON qrza.push_devices FOR UPDATE TO qrza_app
    USING (
        user_id = app.current_user_id()
        OR (app.current_user_id() IS NOT NULL AND expo_push_token = app.presented_push_token())
    )
    WITH CHECK (user_id = app.current_user_id());

ALTER POLICY notifications_insert ON qrza.notifications
    WITH CHECK (
        pg_trigger_depth() > 0
        AND workspace_id = app.current_workspace()
        AND user_id <> app.current_user_id()
        AND actor_user_id = app.current_user_id()
    );
CREATE POLICY notifications_select_caused ON qrza.notifications FOR SELECT TO qrza_app
    USING (actor_user_id = app.current_user_id() AND created_at = now());
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLE_SQL)
    op.execute("ALTER TABLE qrza.push_devices ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE qrza.push_devices FORCE ROW LEVEL SECURITY")
    _run(FUNCTIONS_SQL)
    for fn in (
        "app.presented_push_token()",
        "app.notifications_caused()",
        "app.remove_session_push_devices()",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.presented_push_token() TO qrza_app")
    op.execute("GRANT EXECUTE ON FUNCTION app.notifications_caused() TO qrza_app")
    _run(POLICIES_SQL)
    op.execute("GRANT SELECT, INSERT ON qrza.push_devices TO qrza_app")
    op.execute(
        "GRANT UPDATE (id, user_id, session_id, expo_push_token, platform, app_version, created_at,"
        " updated_at, removed_at) ON qrza.push_devices TO qrza_app"
    )


def downgrade() -> None:
    op.execute("DROP POLICY notifications_select_caused ON qrza.notifications")
    op.execute(
        "ALTER POLICY notifications_insert ON qrza.notifications WITH CHECK ("
        " pg_trigger_depth() > 0 AND workspace_id = app.current_workspace()"
        " AND user_id <> app.current_user_id())"
    )
    op.execute("DROP TRIGGER remove_push_devices ON qrza.auth_sessions")
    op.execute("DROP FUNCTION app.remove_session_push_devices()")
    op.execute("DROP FUNCTION app.notifications_caused()")
    op.execute("DROP TABLE qrza.push_devices")
    op.execute("DROP FUNCTION app.presented_push_token()")
    op.execute("ALTER TABLE qrza.notifications DROP COLUMN actor_user_id")
