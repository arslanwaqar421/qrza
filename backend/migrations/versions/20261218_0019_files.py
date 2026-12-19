"""Uploaded files (receipts and payment proofs) kept in object storage.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-18

A row is made when someone asks to upload (``pending``); the client then posts
the bytes straight to object storage with a presigned POST, calls complete
(``uploaded``), and the worker checks the stored object and marks it ``ready``
or ``quarantined``. Every value a client could choose is fixed by the server:
``guard_file_write`` sets the uploader, the status, the timestamps, the
5-minute upload window and the object key (``ws/{workspace_id}/{id}``) on
insert, and refuses any change to them afterwards.

Transitions:

- ``pending`` -> ``uploaded``: the uploader, while the upload window is open.
- ``uploaded`` -> ``ready`` | ``quarantined``: only in a transaction that set
  ``app.file_check`` to ``on`` (transaction local), which only the worker's
  check does after it read the object itself. qrza_app never runs SQL a client
  wrote, so the setting marks the one code path allowed to make the move; it
  is not a secret. Even a forged move only marks the caller's own file (the
  update policy admits nothing else), downloads are always served with the
  stored type as an attachment, and the move is reachable only from
  ``uploaded``.

Reading: ``app.can_read_file`` decides who sees a row; for now only the
uploader, in the workspace in context. Attaching files to expenses and
settlements widens it to whoever can see the parent record by replacing that
one function. Inserting needs an Owner, Admin or Member of the workspace (a
Viewer only reads), and only while the workspace is not archived. Reports have
no user, so qrza_readonly gets nothing.
Updating also needs the caller to still be an Owner, Admin or Member there, so
someone removed or made a Viewer can neither complete nor have a file checked.

Storage quota: ``app.workspace_file_bytes()`` (SECURITY DEFINER, owned by
qrza_policy) gives an Owner, Admin or Member the bytes the workspace in context
holds in files that are uploaded, ready, or pending in an open upload window,
across all uploaders (RLS shows each caller only their own rows). It returns a
single number, so the API can refuse an upload over the workspace's quota.

Known follow-up: qrza_app deletes nothing, so expired pending rows (and rows
never completed) stay in the table; no maintenance job removes them yet.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_SQL = """
CREATE TABLE qrza.files (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES qrza.workspaces (id),
    uploader_id uuid NOT NULL REFERENCES qrza.users (id),
    purpose text NOT NULL CHECK (purpose IN ('expense_receipt', 'settlement_proof')),
    content_type text NOT NULL CHECK (content_type IN ('image/jpeg', 'image/png', 'image/webp')),
    size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 10485760),
    object_key text NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'uploaded', 'ready', 'quarantined')),
    actual_size_bytes integer CHECK (actual_size_bytes >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    upload_expires_at timestamptz NOT NULL,
    completed_at timestamptz,
    checked_at timestamptz,
    CONSTRAINT ck_files_object_key
        CHECK (object_key = 'ws/' || workspace_id::text || '/' || id::text),
    CONSTRAINT ck_files_ready_size CHECK (
        status <> 'ready' OR actual_size_bytes BETWEEN 1 AND size_bytes
    )
);
CREATE INDEX ix_files_uploader_pending ON qrza.files (uploader_id, workspace_id, upload_expires_at)
    WHERE status = 'pending';
"""

FUNCTIONS_SQL = """
-- Who may read a file row. Attachments will widen this to the parent's readers.
CREATE FUNCTION app.can_read_file(uploader uuid, ws uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT ws = app.current_workspace() AND uploader = app.current_user_id()
$$;

-- Runs as the caller: server-set values, and the only moves a file may make.
CREATE FUNCTION app.guard_file_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.uploader_id := app.current_user_id();
        NEW.object_key := 'ws/' || NEW.workspace_id::text || '/' || NEW.id::text;
        NEW.status := 'pending';
        NEW.actual_size_bytes := NULL;
        NEW.created_at := now();
        NEW.upload_expires_at := now() + interval '5 minutes';
        NEW.completed_at := NULL;
        NEW.checked_at := NULL;
        RETURN NEW;
    END IF;

    IF (NEW.id, NEW.workspace_id, NEW.uploader_id, NEW.purpose, NEW.content_type,
        NEW.size_bytes, NEW.object_key, NEW.created_at, NEW.upload_expires_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.uploader_id, OLD.purpose, OLD.content_type,
        OLD.size_bytes, OLD.object_key, OLD.created_at, OLD.upload_expires_at) THEN
        RAISE EXCEPTION 'a file cannot be rewritten' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'pending' AND NEW.status = 'uploaded' THEN
        IF OLD.upload_expires_at <= now() THEN
            RAISE EXCEPTION 'the upload has expired' USING ERRCODE = 'check_violation';
        END IF;
        NEW.completed_at := now();
        NEW.actual_size_bytes := NULL;
        NEW.checked_at := NULL;
        RETURN NEW;
    END IF;
    IF OLD.status = 'uploaded' AND NEW.status IN ('ready', 'quarantined')
       AND coalesce(current_setting('app.file_check', true), '') = 'on' THEN
        NEW.completed_at := OLD.completed_at;
        NEW.checked_at := now();
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'not allowed to move this file' USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE TRIGGER guard_file_write BEFORE INSERT OR UPDATE ON qrza.files
    FOR EACH ROW EXECUTE FUNCTION app.guard_file_write();
"""

QUOTA_FN = "app.workspace_file_bytes()"

# Runs as qrza_policy (RLS bypassed): one total for the workspace in context,
# only for someone who may upload there.
QUOTA_SQL = """
CREATE FUNCTION app.workspace_file_bytes() RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce(sum(coalesce(f.actual_size_bytes, f.size_bytes)), 0)::bigint
    FROM qrza.files f
    WHERE f.workspace_id = app.current_workspace()
      AND app.member_role(app.current_workspace()) IN ('owner', 'admin', 'member')
      AND (f.status IN ('uploaded', 'ready')
           OR (f.status = 'pending' AND f.upload_expires_at > now()))
$$;
"""

POLICIES_SQL = """
CREATE POLICY files_select ON qrza.files FOR SELECT TO qrza_app
    USING (app.can_read_file(uploader_id, workspace_id));
CREATE POLICY files_insert ON qrza.files FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND uploader_id = app.current_user_id()
        AND app.member_role(workspace_id) IN ('owner', 'admin', 'member')
        AND app.workspace_is_writable(workspace_id)
    );
CREATE POLICY files_update ON qrza.files FOR UPDATE TO qrza_app
    USING (
        uploader_id = app.current_user_id()
        AND workspace_id = app.current_workspace()
        AND app.member_role(workspace_id) IN ('owner', 'admin', 'member')
    )
    WITH CHECK (uploader_id = app.current_user_id() AND workspace_id = app.current_workspace());
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLE_SQL)
    op.execute("ALTER TABLE qrza.files ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE qrza.files FORCE ROW LEVEL SECURITY")
    _run(FUNCTIONS_SQL)
    for fn in ("app.can_read_file(uuid, uuid)", "app.guard_file_write()"):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.can_read_file(uuid, uuid) TO qrza_app")
    # Same pattern as 0016: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT SELECT ON qrza.files TO qrza_policy")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(QUOTA_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {QUOTA_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {QUOTA_FN} TO qrza_app")
    op.execute(f"ALTER FUNCTION {QUOTA_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    _run(POLICIES_SQL)
    op.execute("GRANT SELECT, INSERT ON qrza.files TO qrza_app")
    op.execute(
        "GRANT UPDATE (status, actual_size_bytes, completed_at, checked_at)"
        " ON qrza.files TO qrza_app"
    )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {QUOTA_FN}")
    op.execute("REVOKE SELECT ON qrza.files FROM qrza_policy")
    op.execute("DROP TABLE qrza.files")
    op.execute("DROP FUNCTION app.guard_file_write()")
    op.execute("DROP FUNCTION app.can_read_file(uuid, uuid)")
