"""Report exports: CSV and PDF files of a report, built by the worker.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-18

A row is made when someone asks for an export (``queued``), once the API has
checked they may read the matching report; the worker then builds it as them
(``running``), uploads the file and marks it ``ready``, or ``failed`` with an
``error_code``. ``filters`` holds the resolved period (``from``, ``to``) and
``oversight``. Every value a client could choose about where the file goes is
fixed by the server: ``guard_report_export`` sets the requester, the status,
the times and the object key (``exports/ws/{workspace_id}/{id}.{format}``) on
insert, and refuses any change to the request afterwards.

Transitions, each only in a transaction that set ``app.export_build`` to ``on``
(transaction local), which only the worker's build does, as the files check
does with ``app.file_check`` (migration 0019), and the API when it could not queue
a build (to fail it at once). qrza_app never runs SQL a client
wrote, so the setting marks the one code path allowed to make the move; it is
not a secret. Even a forged move only touches the caller's own export.

- ``queued`` -> ``running``.
- ``running`` -> ``ready``: with the file's size; the guard sets
  ``finished_at`` and ``expires_at`` (24 hours later, when the bucket's
  lifecycle rule has removed the object too).
- ``queued`` | ``running`` -> ``failed``: with an error code.

Reading and changing: only the requester, in the workspace in context.
Inserting also needs them to be an active member there. Updating does not, so
the worker can still mark the export of someone who has left as failed.
Reports have no user, so qrza_readonly gets nothing.

Indexes for the reports themselves (migration 0005 indexes expenses by group
only, and settlements by debt and group): expenses by workspace and date, for
the workspace and personal reports, which read every group's; and completed
settlements by payer and by recipient, for the payments in the personal report.
Each report statement also has a time limit (``repo.reports``).

Known follow-up: qrza_app deletes nothing, so old rows stay; their objects
under ``exports/`` expire with the bucket's lifecycle rule.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_EXPORT_BYTES = 5 * 1024 * 1024

TABLE_SQL = f"""
CREATE TABLE qrza.report_exports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES qrza.workspaces (id),
    requested_by uuid NOT NULL REFERENCES qrza.users (id),
    scope text NOT NULL CHECK (scope IN ('personal', 'group', 'workspace')),
    group_id uuid,
    format text NOT NULL CHECK (format IN ('csv', 'pdf')),
    filters jsonb NOT NULL
        CHECK (jsonb_typeof(filters) = 'object' AND octet_length(filters::text) <= 200),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'ready', 'failed')),
    object_key text NOT NULL UNIQUE,
    size_bytes integer CHECK (size_bytes BETWEEN 0 AND {MAX_EXPORT_BYTES}),
    error_code text CHECK (error_code ~ '^[a-z_]{{1,40}}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    expires_at timestamptz,
    CONSTRAINT fk_report_exports_group FOREIGN KEY (workspace_id, group_id)
        REFERENCES qrza.groups (workspace_id, id),
    CONSTRAINT ck_report_exports_group CHECK ((scope = 'group') = (group_id IS NOT NULL)),
    CONSTRAINT ck_report_exports_object_key CHECK (
        object_key = 'exports/ws/' || workspace_id::text || '/' || id::text || '.' || format
    ),
    CONSTRAINT ck_report_exports_ready CHECK (
        status <> 'ready' OR (size_bytes IS NOT NULL AND expires_at IS NOT NULL)
    ),
    CONSTRAINT ck_report_exports_failed CHECK ((status = 'failed') = (error_code IS NOT NULL))
);
CREATE INDEX ix_report_exports_requester ON qrza.report_exports
    (requested_by, workspace_id, created_at) WHERE status IN ('queued', 'running');
"""

REPORT_INDEXES_SQL = """
CREATE INDEX ix_expenses_workspace_date ON qrza.expenses (workspace_id, expense_date)
    WHERE status = 'active';
CREATE INDEX ix_settlements_payer_completed ON qrza.settlements
    (workspace_id, payer_user_id, completed_at) WHERE status = 'completed';
CREATE INDEX ix_settlements_recipient_completed ON qrza.settlements
    (workspace_id, recipient_user_id, completed_at) WHERE status = 'completed';
"""

# Runs as the caller.
FUNCTIONS_SQL = """
CREATE FUNCTION app.guard_report_export() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.requested_by := app.current_user_id();
        NEW.object_key := 'exports/ws/' || NEW.workspace_id::text || '/' || NEW.id::text
            || '.' || NEW.format;
        NEW.status := 'queued';
        NEW.size_bytes := NULL;
        NEW.error_code := NULL;
        NEW.created_at := now();
        NEW.finished_at := NULL;
        NEW.expires_at := NULL;
        RETURN NEW;
    END IF;

    IF (NEW.id, NEW.workspace_id, NEW.requested_by, NEW.scope, NEW.group_id, NEW.format,
        NEW.filters, NEW.object_key, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.requested_by, OLD.scope, OLD.group_id, OLD.format,
        OLD.filters, OLD.object_key, OLD.created_at) THEN
        RAISE EXCEPTION 'an export cannot be rewritten' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF coalesce(current_setting('app.export_build', true), '') <> 'on' THEN
        RAISE EXCEPTION 'not allowed to move this export' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'queued' AND NEW.status = 'running' THEN
        NEW.size_bytes := NULL;
        NEW.error_code := NULL;
        NEW.finished_at := NULL;
        NEW.expires_at := NULL;
        RETURN NEW;
    END IF;
    IF OLD.status = 'running' AND NEW.status = 'ready' THEN
        NEW.error_code := NULL;
        NEW.finished_at := now();
        NEW.expires_at := now() + interval '24 hours';
        RETURN NEW;
    END IF;
    IF OLD.status IN ('queued', 'running') AND NEW.status = 'failed' THEN
        NEW.size_bytes := NULL;
        NEW.finished_at := now();
        NEW.expires_at := NULL;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'not allowed to move this export' USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE TRIGGER guard_report_export BEFORE INSERT OR UPDATE ON qrza.report_exports
    FOR EACH ROW EXECUTE FUNCTION app.guard_report_export();
"""

POLICIES_SQL = """
CREATE POLICY report_exports_select ON qrza.report_exports FOR SELECT TO qrza_app
    USING (requested_by = app.current_user_id() AND workspace_id = app.current_workspace());
CREATE POLICY report_exports_insert ON qrza.report_exports FOR INSERT TO qrza_app
    WITH CHECK (
        requested_by = app.current_user_id()
        AND workspace_id = app.current_workspace()
        AND app.member_role(workspace_id) IS NOT NULL
    );
CREATE POLICY report_exports_update ON qrza.report_exports FOR UPDATE TO qrza_app
    USING (requested_by = app.current_user_id() AND workspace_id = app.current_workspace())
    WITH CHECK (requested_by = app.current_user_id() AND workspace_id = app.current_workspace());
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(REPORT_INDEXES_SQL)
    _run(TABLE_SQL)
    op.execute("ALTER TABLE qrza.report_exports ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE qrza.report_exports FORCE ROW LEVEL SECURITY")
    _run(FUNCTIONS_SQL)
    op.execute("REVOKE ALL ON FUNCTION app.guard_report_export() FROM PUBLIC")
    _run(POLICIES_SQL)
    op.execute("GRANT SELECT, INSERT ON qrza.report_exports TO qrza_app")
    op.execute(
        "GRANT UPDATE (status, size_bytes, error_code, finished_at, expires_at)"
        " ON qrza.report_exports TO qrza_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE qrza.report_exports")
    op.execute("DROP FUNCTION app.guard_report_export()")
    op.execute("DROP INDEX qrza.ix_settlements_recipient_completed")
    op.execute("DROP INDEX qrza.ix_settlements_payer_completed")
    op.execute("DROP INDEX qrza.ix_expenses_workspace_date")
