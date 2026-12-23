"""Clean-up jobs for dead rows and expired invitations (SAD 4.6 and 7.1).

Old read notifications, abandoned uploads, expired exports and delivered outbox
events are deleted; pending invitations past their expiry are marked expired.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-23

The worker's ``qrza.clean_up`` task (beat, hourly, ``scheduled`` queue) asks
``app.cleanup_workspaces`` (read-only, SECURITY DEFINER, owned by qrza_policy)
which workspaces have something to clean, ids only, then works through them one
at a time with that workspace in context and no user (the system). Every step
is bounded and only ever matches rows that are already dead, so running it twice,
or two runs at once, removes nothing more.

- ``qrza_app`` still deletes nothing. Deleting is done by four SECURITY DEFINER
  functions owned by ``qrza_janitor`` (created by bootstrap-db: NOLOGIN,
  BYPASSRLS like qrza_policy, and nobody's member but the owner's, WITH INHERIT
  FALSE). It holds DELETE on these four tables and SELECT on only the columns the
  functions read, nothing else. Each function deletes at most ``p_limit`` rows
  (at most 1000), in the current workspace only (notifications and outbox events
  with no workspace, such as security notices, when none is in context; the job
  makes one such pass), matching a fixed rule:
    ``app.purge_read_notifications``: read, and created over 30 days ago;
    ``app.purge_abandoned_uploads``: still pending once the upload window has
    passed (completing then is refused), returning their object keys;
    ``app.purge_expired_exports``: ready and past their download expiry,
    returning their object keys;
    ``app.purge_delivered_outbox``: published over 3 days ago (delivery retries
    end within the hour).
  The worker deletes the returned objects after the rows are committed; one it
  misses is expired by the bucket's lifecycle rule within a day.
- Invitations are not deleted: a pending one past its expiry is marked
  'expired', by ``qrza_app`` in that system context. ``invitations_expire`` and
  ``group_invitations_expire`` let it update only those rows, only there, and only
  to 'expired'; ``app.expire_invitations()`` (runs as the caller) issues the two
  updates without a WHERE clause, so no SELECT policy is needed and the job never
  reads an invitation. Both guards now accept that one change from anyone: it
  records a fact (such an invitation can no longer be used) and changes nothing
  else. The audit triggers record it with the system as the actor.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0046"
down_revision: str | Sequence[str] | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WORKSPACES_FN = "app.cleanup_workspaces(integer)"
EXPIRE_FN = "app.expire_invitations()"
PURGE_FNS = (
    "app.purge_read_notifications(integer)",
    "app.purge_abandoned_uploads(integer)",
    "app.purge_expired_exports(integer)",
    "app.purge_delivered_outbox(integer)",
)

# The columns qrza_janitor reads, per table it deletes from.
JANITOR_COLUMNS = {
    "notifications": "id, workspace_id, read_at, created_at",
    "files": "id, workspace_id, status, upload_expires_at, object_key",
    "report_exports": "id, workspace_id, status, expires_at, object_key",
    "outbox_events": "id, workspace_id, published_at",
}

INDEXES_SQL = (
    "CREATE INDEX ix_notifications_read_created ON qrza.notifications (created_at)"
    " WHERE read_at IS NOT NULL",
    "CREATE INDEX ix_outbox_events_published ON qrza.outbox_events (published_at)"
    " WHERE published_at IS NOT NULL",
)

WORKSPACES_SQL = """
CREATE FUNCTION app.cleanup_workspaces(p_limit integer) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT ws FROM (
        SELECT n.workspace_id FROM qrza.notifications n
        WHERE n.read_at IS NOT NULL AND n.created_at < now() - interval '30 days'
        UNION
        SELECT f.workspace_id FROM qrza.files f
        WHERE f.status = 'pending' AND f.upload_expires_at <= now()
        UNION
        SELECT x.workspace_id FROM qrza.report_exports x
        WHERE x.status = 'ready' AND x.expires_at <= now()
        UNION
        SELECT e.workspace_id FROM qrza.outbox_events e
        WHERE e.published_at < now() - interval '3 days'
        UNION
        SELECT i.workspace_id FROM qrza.workspace_invitations i
        WHERE i.status = 'pending' AND i.expires_at <= now()
        UNION
        SELECT g.workspace_id FROM qrza.group_invitations g
        WHERE g.status = 'pending' AND g.expires_at <= now()
    ) due (ws)
    WHERE ws IS NOT NULL
    ORDER BY ws
    LIMIT least(greatest(p_limit, 0), 1000)
$$
"""

PURGE_SQL = (
    """
CREATE FUNCTION app.purge_read_notifications(p_limit integer) RETURNS integer
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH gone AS (
        DELETE FROM qrza.notifications WHERE id IN (
            SELECT n.id FROM qrza.notifications n
            WHERE n.workspace_id IS NOT DISTINCT FROM app.current_workspace()
              AND n.read_at IS NOT NULL AND n.created_at < now() - interval '30 days'
            ORDER BY n.created_at
            LIMIT least(greatest(p_limit, 0), 1000))
        RETURNING 1)
    SELECT count(*)::integer FROM gone
$$
""",
    """
CREATE FUNCTION app.purge_abandoned_uploads(p_limit integer) RETURNS SETOF text
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    DELETE FROM qrza.files WHERE id IN (
        SELECT f.id FROM qrza.files f
        WHERE f.workspace_id = app.current_workspace()
          AND f.status = 'pending' AND f.upload_expires_at <= now()
        ORDER BY f.upload_expires_at
        LIMIT least(greatest(p_limit, 0), 1000))
    RETURNING object_key
$$
""",
    """
CREATE FUNCTION app.purge_expired_exports(p_limit integer) RETURNS SETOF text
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    DELETE FROM qrza.report_exports WHERE id IN (
        SELECT x.id FROM qrza.report_exports x
        WHERE x.workspace_id = app.current_workspace()
          AND x.status = 'ready' AND x.expires_at <= now()
        ORDER BY x.expires_at
        LIMIT least(greatest(p_limit, 0), 1000))
    RETURNING object_key
$$
""",
    """
CREATE FUNCTION app.purge_delivered_outbox(p_limit integer) RETURNS integer
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH gone AS (
        DELETE FROM qrza.outbox_events WHERE id IN (
            SELECT e.id FROM qrza.outbox_events e
            WHERE e.workspace_id IS NOT DISTINCT FROM app.current_workspace()
              AND e.published_at < now() - interval '3 days'
            ORDER BY e.published_at
            LIMIT least(greatest(p_limit, 0), 1000))
        RETURNING 1)
    SELECT count(*)::integer FROM gone
$$
""",
)

# The system (a workspace in context, no user) may mark that workspace's pending
# invitations past their expiry expired, and nothing else. UPDATE only: without a
# SELECT policy the job cannot read them, which is why app.expire_invitations
# updates without a WHERE clause.
POLICIES_SQL = """
CREATE POLICY invitations_expire ON qrza.workspace_invitations FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace() AND app.current_user_id() IS NULL
        AND status = 'pending' AND expires_at <= now()
    )
    WITH CHECK (workspace_id = app.current_workspace() AND status = 'expired');
CREATE POLICY group_invitations_expire ON qrza.group_invitations FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace() AND app.current_user_id() IS NULL
        AND status = 'pending' AND expires_at <= now()
    )
    WITH CHECK (workspace_id = app.current_workspace() AND status = 'expired');
"""

EXPIRE_SQL = """
CREATE FUNCTION app.expire_invitations() RETURNS integer
LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog AS $$
DECLARE
    workspace_rows integer;
    group_rows integer;
BEGIN
    IF app.current_workspace() IS NULL OR app.current_user_id() IS NOT NULL THEN
        RETURN 0;
    END IF;
    -- No WHERE: the *_expire policies pick the rows (see above).
    UPDATE qrza.workspace_invitations SET status = 'expired';
    GET DIAGNOSTICS workspace_rows = ROW_COUNT;
    UPDATE qrza.group_invitations SET status = 'expired';
    GET DIAGNOSTICS group_rows = ROW_COUNT;
    RETURN workspace_rows + group_rows;
END $$
"""

REWRITE_CHECK = """        RAISE EXCEPTION 'an invitation cannot be rewritten'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
"""

WORKSPACE_EXPIRY_RULE = """    -- Anyone may record that a pending invitation's expiry has passed (the
    -- clean-up job does, as the system); nothing else changes.
    IF OLD.status = 'pending' AND NEW.status = 'expired' AND OLD.expires_at <= now()
       AND (NEW.use_count, NEW.responded_by, NEW.responded_at)
           IS NOT DISTINCT FROM (OLD.use_count, OLD.responded_by, OLD.responded_at) THEN
        RETURN NEW;
    END IF;
"""

GROUP_EXPIRY_RULE = """    -- Anyone may record that a pending invitation's expiry has passed (the
    -- clean-up job does, as the system); nothing else changes.
    IF OLD.status = 'pending' AND NEW.status = 'expired' AND OLD.expires_at <= now()
       AND (NEW.responded_by, NEW.responded_at)
           IS NOT DISTINCT FROM (OLD.responded_by, OLD.responded_at) THEN
        RETURN NEW;
    END IF;
"""

# As in 0043, for the downgrade.
PREVIOUS_WORKSPACE_GUARD_SQL = """
CREATE OR REPLACE FUNCTION app.guard_invitation_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean := app.has_role(ARRAY['owner', 'admin']);
    ws_type text;
    ws_status text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.workspace_id IS DISTINCT FROM app.current_workspace() OR NOT manager THEN
            RAISE EXCEPTION 'not allowed to invite to this workspace'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        -- An Admin cannot make Admins, by invitation or otherwise.
        IF NEW.role = 'admin' AND NOT app.has_role(ARRAY['owner']) THEN
            RAISE EXCEPTION 'only the owner can invite an admin'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        SELECT w.type, w.status INTO ws_type, ws_status
        FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
        IF ws_status IS DISTINCT FROM 'active' THEN
            RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
        END IF;
        IF ws_type IS DISTINCT FROM 'organization' THEN
            RAISE EXCEPTION 'a personal workspace has no other members'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.expires_at <= now() OR NEW.expires_at > now() + interval '30 days' THEN
            RAISE EXCEPTION 'an invitation must expire within 30 days'
                USING ERRCODE = 'check_violation';
        END IF;
        -- Server-owned.
        NEW.created_by := app.current_user_id();
        NEW.created_at := now();
        NEW.use_count := 0;
        NEW.status := 'pending';
        NEW.responded_by := NULL;
        NEW.responded_at := NULL;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.workspace_id, NEW.kind, NEW.email, NEW.token_hash, NEW.role, NEW.max_uses,
        NEW.expires_at, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.kind, OLD.email, OLD.token_hash, OLD.role, OLD.max_uses,
        OLD.expires_at, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'an invitation cannot be rewritten'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'pending' AND NEW.status = 'revoked'
       AND (NEW.use_count, NEW.responded_by, NEW.responded_at)
           IS NOT DISTINCT FROM (OLD.use_count, OLD.responded_by, OLD.responded_at) THEN
        IF manager THEN
            -- By hand, only the Owner revokes an Admin invitation. The database's
            -- own revocations, from triggers on workspace_members (depth 2 and
            -- more), may revoke any: the app has no TRIGGER privilege, so no
            -- statement of its own runs that deep.
            IF OLD.role = 'admin' AND NOT app.has_role(ARRAY['owner'])
               AND pg_trigger_depth() < 2 THEN
                RAISE EXCEPTION 'only the owner can revoke an admin invitation'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NOT app.workspace_is_writable(OLD.workspace_id) THEN
                RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END IF;
    END IF;
    -- The invitee declining an email invitation addressed to them: it counts no
    -- use, and stamps the caller and now(). A link is shared, so nobody declines
    -- it for everyone.
    IF NEW.status = 'rejected' AND OLD.kind = 'email' THEN
        IF NOT app.invitation_acceptable(OLD.id) THEN
            RAISE EXCEPTION 'not allowed to change this invitation'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        NEW.use_count := OLD.use_count;
        NEW.responded_by := app.current_user_id();
        NEW.responded_at := now();
        RETURN NEW;
    END IF;
    -- Otherwise the one change is the invitee accepting: whatever was sent, it
    -- counts one use by the caller, now.
    IF NOT app.invitation_acceptable(OLD.id) THEN
        RAISE EXCEPTION 'not allowed to change this invitation'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.use_count := OLD.use_count + 1;
    NEW.responded_by := app.current_user_id();
    NEW.responded_at := now();
    NEW.status := CASE
        WHEN OLD.kind = 'email' THEN 'accepted'
        WHEN OLD.max_uses IS NOT NULL AND OLD.use_count + 1 >= OLD.max_uses THEN 'exhausted'
        ELSE 'pending'
    END;
    RETURN NEW;
END $$;
"""

# As in 0016 (made replaceable), for the downgrade.
PREVIOUS_GROUP_GUARD_SQL = """
CREATE OR REPLACE FUNCTION app.guard_group_invitation_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    ws_type text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.workspace_id IS DISTINCT FROM app.current_workspace()
           OR NOT app.is_group_manager(NEW.group_id) THEN
            RAISE EXCEPTION 'not allowed to invite to this group'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        SELECT w.type INTO ws_type FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
        IF ws_type IS DISTINCT FROM 'organization' THEN
            RAISE EXCEPTION 'personal_workspace_restricted: a personal workspace takes no one else'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.invitee_email IS NULL OR NEW.invitee_user_id IS NOT NULL THEN
            RAISE EXCEPTION 'a group invitation is addressed to an email'
                USING ERRCODE = 'check_violation';
        END IF;
        -- Answers only an Owner or Admin: anyone else would learn whose email
        -- belongs to a member. Accepting refuses members either way.
        IF app.workspace_member_email(NEW.invitee_email) THEN
            RAISE EXCEPTION 'already_workspace_member: add workspace members directly'
                USING ERRCODE = 'check_violation';
        END IF;
        -- Server-owned.
        NEW.created_by := app.current_user_id();
        NEW.created_at := now();
        NEW.expires_at := now() + interval '7 days';
        NEW.status := 'pending';
        NEW.responded_by := NULL;
        NEW.responded_at := NULL;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.workspace_id, NEW.group_id, NEW.invitee_email::text, NEW.invitee_user_id,
        NEW.token_hash, NEW.expires_at, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.group_id, OLD.invitee_email::text, OLD.invitee_user_id,
        OLD.token_hash, OLD.expires_at, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'an invitation cannot be rewritten'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- A manager revokes a pending invitation, or marks one past its expiry expired.
    IF OLD.status = 'pending' AND NEW.status IN ('revoked', 'expired')
       AND (NEW.responded_by, NEW.responded_at)
           IS NOT DISTINCT FROM (OLD.responded_by, OLD.responded_at)
       AND app.is_group_manager(OLD.group_id) THEN
        IF NEW.status = 'expired' AND OLD.expires_at > now() THEN
            RAISE EXCEPTION 'the invitation has not expired yet'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status = 'revoked' AND NOT app.group_is_writable(OLD.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    -- Otherwise only the invitee answers: accepting (never as a member of the
    -- workspace) or rejecting, stamped with the caller and now().
    IF OLD.status <> 'pending' OR NEW.status NOT IN ('accepted', 'rejected')
       OR NOT app.group_invitation_acceptable(OLD.id)
       OR (NEW.status = 'accepted' AND app.member_role(OLD.workspace_id) IS NOT NULL) THEN
        RAISE EXCEPTION 'not allowed to change this invitation'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.responded_by := app.current_user_id();
    NEW.responded_at := now();
    RETURN NEW;
END $$;
"""

WORKSPACE_GUARD_SQL = PREVIOUS_WORKSPACE_GUARD_SQL.replace(
    REWRITE_CHECK, REWRITE_CHECK + WORKSPACE_EXPIRY_RULE, 1
)
GROUP_GUARD_SQL = PREVIOUS_GROUP_GUARD_SQL.replace(
    REWRITE_CHECK, REWRITE_CHECK + GROUP_EXPIRY_RULE, 1
)


def upgrade() -> None:
    for statement in INDEXES_SQL:
        op.execute(statement)

    op.execute(WORKSPACE_GUARD_SQL)
    op.execute(GROUP_GUARD_SQL)
    for statement in split_statements(POLICIES_SQL):
        op.execute(statement)
    op.execute(EXPIRE_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {EXPIRE_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {EXPIRE_FN} TO qrza_app")

    # Same pattern as 0045: the role needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT SELECT ON qrza.notifications, qrza.report_exports TO qrza_policy")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(WORKSPACES_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {WORKSPACES_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {WORKSPACES_FN} TO qrza_app")
    op.execute(f"ALTER FUNCTION {WORKSPACES_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    for table, columns in JANITOR_COLUMNS.items():
        op.execute(f"GRANT SELECT ({columns}), DELETE ON qrza.{table} TO qrza_janitor")
    op.execute("GRANT EXECUTE ON FUNCTION app.current_workspace() TO qrza_janitor")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_janitor")
    for signature, sql in zip(PURGE_FNS, PURGE_SQL, strict=True):
        op.execute(sql)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO qrza_app")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO qrza_janitor")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_janitor")


def downgrade() -> None:
    for signature in PURGE_FNS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("REVOKE EXECUTE ON FUNCTION app.current_workspace() FROM qrza_janitor")
    for table in JANITOR_COLUMNS:
        op.execute(f"REVOKE ALL ON qrza.{table} FROM qrza_janitor")
    op.execute(f"DROP FUNCTION {WORKSPACES_FN}")
    op.execute("REVOKE SELECT ON qrza.notifications, qrza.report_exports FROM qrza_policy")
    op.execute(f"DROP FUNCTION {EXPIRE_FN}")
    op.execute("DROP POLICY group_invitations_expire ON qrza.group_invitations")
    op.execute("DROP POLICY invitations_expire ON qrza.workspace_invitations")
    op.execute(PREVIOUS_GROUP_GUARD_SQL)
    op.execute(PREVIOUS_WORKSPACE_GUARD_SQL)
    op.execute("DROP INDEX qrza.ix_outbox_events_published")
    op.execute("DROP INDEX qrza.ix_notifications_read_created")
