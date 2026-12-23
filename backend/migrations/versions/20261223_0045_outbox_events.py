"""Transactional outbox for notification delivery (SAD 7.1, DB design 6.6).

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-23

``outbox_events`` holds one row per piece of background work, written in the
transaction that caused it, so work is never queued for a change that rolled
back and never lost for one that committed. The only event for now is
``notification.created``: deliver one notification to its recipient.

- ``app.notifications_caused()`` (0018, runs as the caller, last before COMMIT)
  now also writes a ``notification.created`` event for each notification the
  transaction caused, then returns them as before. ``outbox_insert`` accepts an
  event only for such a notification (its actor is the caller and it was written
  in this transaction), for its own recipient and workspace.
- A row belongs to the recipient (``user_id``): they alone see and update it,
  under row-level security. The relay asks ``app.outbox_pending_recipients``
  (read-only, SECURITY DEFINER, owned by qrza_policy) which recipients have events
  ready, ids only, then claims each one's rows as them with FOR UPDATE SKIP
  LOCKED, queues the work and stamps ``published_at``. A failed publish counts an
  attempt and waits (``available_at``) before the next.
- The consumer reads ``processed_at`` as the recipient before it works, and
  stamps it once the work is done: a second delivery of the same event finds it
  stamped and does nothing, and a worker that died midway left it unstamped.
- ``guard_outbox_write`` (runs as the caller) makes every column server-owned on
  insert; afterwards only the delivery columns change, ``published_at`` and
  ``processed_at`` once each (to now()), and ``attempts`` never goes down.

Reports never see the outbox.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0045"
down_revision: str | Sequence[str] | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PENDING_FN = "app.outbox_pending_recipients(integer)"
GUARD_FN = "app.guard_outbox_write()"

TABLE_SQL = """
CREATE TABLE qrza.outbox_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    workspace_id uuid REFERENCES qrza.workspaces (id),
    event_type text NOT NULL CHECK (event_type IN ('notification.created')),
    aggregate_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    available_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    processed_at timestamptz,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error text CHECK (char_length(last_error) <= 200),
    UNIQUE (event_type, aggregate_id, user_id)
);
CREATE INDEX ix_outbox_events_unpublished ON qrza.outbox_events (user_id, id)
    WHERE published_at IS NULL;
"""

GUARD_SQL = """
CREATE FUNCTION app.guard_outbox_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        -- Server-owned, whatever was sent.
        NEW.created_at := now();
        NEW.available_at := now();
        NEW.published_at := NULL;
        NEW.processed_at := NULL;
        NEW.attempts := 0;
        NEW.last_error := NULL;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.user_id, NEW.workspace_id, NEW.event_type, NEW.aggregate_id, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.user_id, OLD.workspace_id, OLD.event_type, OLD.aggregate_id, OLD.created_at)
    THEN
        RAISE EXCEPTION 'an outbox event cannot be rewritten'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.published_at IS DISTINCT FROM OLD.published_at THEN
        IF OLD.published_at IS NOT NULL OR NEW.published_at IS NULL THEN
            RAISE EXCEPTION 'an outbox event is published once'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        NEW.published_at := now();
    END IF;
    IF NEW.processed_at IS DISTINCT FROM OLD.processed_at THEN
        IF OLD.processed_at IS NOT NULL OR NEW.processed_at IS NULL THEN
            RAISE EXCEPTION 'an outbox event is processed once'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        NEW.processed_at := now();
    END IF;
    IF NEW.attempts < OLD.attempts THEN
        RAISE EXCEPTION 'attempts only go up' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER guard_outbox_write BEFORE INSERT OR UPDATE ON qrza.outbox_events
    FOR EACH ROW EXECUTE FUNCTION app.guard_outbox_write();
"""

POLICIES_SQL = """
CREATE POLICY outbox_select ON qrza.outbox_events FOR SELECT
    USING (user_id = app.current_user_id());
CREATE POLICY outbox_update ON qrza.outbox_events FOR UPDATE
    USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id());
-- Only for a notification the caller caused in this transaction (the caller sees
-- those through notifications_select_caused), for its recipient and workspace.
CREATE POLICY outbox_insert ON qrza.outbox_events FOR INSERT TO qrza_app
    WITH CHECK (
        event_type = 'notification.created'
        AND EXISTS (
            SELECT 1 FROM qrza.notifications n
            WHERE n.id = aggregate_id
              AND n.user_id = outbox_events.user_id
              AND n.workspace_id IS NOT DISTINCT FROM outbox_events.workspace_id
              AND n.actor_user_id = app.current_user_id()
              AND n.created_at = now()
        )
    );
"""

PENDING_SQL = """
CREATE FUNCTION app.outbox_pending_recipients(p_limit integer) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT e.user_id FROM qrza.outbox_events e
    WHERE e.published_at IS NULL AND e.available_at <= now()
    GROUP BY e.user_id
    ORDER BY min(e.id)
    LIMIT least(greatest(p_limit, 0), 1000)
$$
"""

CAUSED_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.notifications_caused()
RETURNS TABLE (notification_id uuid, recipient_id uuid)
LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog AS $$
BEGIN
    IF pg_current_xact_id_if_assigned() IS NULL OR app.current_user_id() IS NULL THEN
        RETURN;
    END IF;
    SET CONSTRAINTS qrza.notify_expense IMMEDIATE;{outbox}
    RETURN QUERY
        SELECT n.id, n.user_id FROM qrza.notifications n
        WHERE n.actor_user_id = app.current_user_id() AND n.created_at = now();
END $$
"""

OUTBOX_INSERT = """
    INSERT INTO qrza.outbox_events (user_id, workspace_id, event_type, aggregate_id)
        SELECT n.user_id, n.workspace_id, 'notification.created', n.id
        FROM qrza.notifications n
        WHERE n.actor_user_id = app.current_user_id() AND n.created_at = now()
        ORDER BY n.id
        ON CONFLICT DO NOTHING;"""

CAUSED_SQL = CAUSED_TEMPLATE.replace("{outbox}", OUTBOX_INSERT)
# As in 0018, for the downgrade.
PREVIOUS_CAUSED_SQL = CAUSED_TEMPLATE.replace("{outbox}", "")


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLE_SQL)
    _run(GUARD_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {GUARD_FN} FROM PUBLIC")
    op.execute("ALTER TABLE qrza.outbox_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE qrza.outbox_events FORCE ROW LEVEL SECURITY")
    _run(POLICIES_SQL)
    op.execute("GRANT SELECT, INSERT ON qrza.outbox_events TO qrza_app")
    op.execute(
        "GRANT UPDATE (available_at, published_at, processed_at, attempts, last_error)"
        " ON qrza.outbox_events TO qrza_app"
    )
    op.execute(CAUSED_SQL)

    # Same pattern as 0014: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT SELECT ON qrza.outbox_events TO qrza_policy")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(PENDING_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {PENDING_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PENDING_FN} TO qrza_app")
    op.execute(f"ALTER FUNCTION {PENDING_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {PENDING_FN}")
    op.execute(PREVIOUS_CAUSED_SQL)
    op.execute("DROP TABLE qrza.outbox_events")
    op.execute(f"DROP FUNCTION {GUARD_FN}")
