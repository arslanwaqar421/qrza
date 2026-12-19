"""Files attached to expenses (receipts) and settlements (payment proof).

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-18

A file is attached at most once (``file_id`` is the key of both tables), and
only when it is ``ready``, in the same workspace, uploaded by the caller and
uploaded for that purpose (``expense_receipt`` / ``settlement_proof``). The
guard triggers run as the caller, so every row they read is one the caller can
see, and they set who attached it and when.

- Expenses: the creator or someone on the current revision (payer or split),
  never a Viewer, while the expense is active and its group writable; at most
  10 attached at once. qrza_app deletes nothing, so detaching is an update that
  sets ``detached_at``/``detached_by`` once, by who attached it or an Owner or
  Admin (both still able to write in the group).
- Settlements: the payer or the recipient, still able to write in the group,
  while the settlement is pending or completed; at most 3; never detached
  (proof is evidence).

The limits are counted after a transaction-scoped advisory lock on the parent
record, so concurrent attaches cannot pass them.

Reading: an attachment row is visible to whoever can see its expense or
settlement (through those tables' own policies); a detached one only to who
detached it. ``app.can_read_file`` now admits a file to its uploader while a
workspace member, to anyone who can see an active expense attachment of it,
and to workspace members who can see a settlement attachment of it (external
participants never get payment proof). It stays SECURITY INVOKER: it reads the attachment tables with the caller's
RLS, and their SELECT policies never read ``files``, so there is no cycle.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXPENSE_LIMIT = 10
SETTLEMENT_LIMIT = 3

TABLES_SQL = """
ALTER TABLE qrza.files ADD CONSTRAINT uq_files_workspace_id_id UNIQUE (workspace_id, id);

CREATE TABLE qrza.expense_attachments (
    file_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    expense_id uuid NOT NULL,
    attached_by uuid NOT NULL REFERENCES qrza.users (id),
    attached_at timestamptz NOT NULL DEFAULT now(),
    detached_at timestamptz,
    detached_by uuid REFERENCES qrza.users (id),
    CONSTRAINT pk_expense_attachments PRIMARY KEY (file_id),
    CONSTRAINT fk_expense_attachments_expense FOREIGN KEY (workspace_id, expense_id)
        REFERENCES qrza.expenses (workspace_id, id),
    CONSTRAINT fk_expense_attachments_file FOREIGN KEY (workspace_id, file_id)
        REFERENCES qrza.files (workspace_id, id),
    CONSTRAINT ck_expense_attachments_detached
        CHECK ((detached_at IS NULL) = (detached_by IS NULL))
);
CREATE INDEX ix_expense_attachments_expense ON qrza.expense_attachments (expense_id)
    WHERE detached_at IS NULL;

CREATE TABLE qrza.settlement_attachments (
    file_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    settlement_id uuid NOT NULL,
    attached_by uuid NOT NULL REFERENCES qrza.users (id),
    attached_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_settlement_attachments PRIMARY KEY (file_id),
    CONSTRAINT fk_settlement_attachments_settlement FOREIGN KEY (workspace_id, settlement_id)
        REFERENCES qrza.settlements (workspace_id, id),
    CONSTRAINT fk_settlement_attachments_file FOREIGN KEY (workspace_id, file_id)
        REFERENCES qrza.files (workspace_id, id)
);
CREATE INDEX ix_settlement_attachments_settlement ON qrza.settlement_attachments (settlement_id);
"""

# The file checks both guards share: the caller's own ready upload of this
# workspace, made for ``purpose``.
FILE_CHECK = """
    SELECT f.status, f.purpose INTO upload FROM qrza.files f
    WHERE f.id = NEW.file_id AND f.workspace_id = NEW.workspace_id
      AND f.uploader_id = app.current_user_id();
    IF NOT FOUND THEN
        RAISE EXCEPTION 'file not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF upload.status <> 'ready' THEN
        RAISE EXCEPTION 'the file is not ready' USING ERRCODE = 'check_violation';
    END IF;
    IF upload.purpose <> '{purpose}' THEN
        RAISE EXCEPTION 'the file was uploaded for another purpose'
            USING ERRCODE = 'check_violation';
    END IF;
"""

FUNCTIONS_SQL = f"""
CREATE FUNCTION app.guard_expense_attachment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    me uuid := app.current_user_id();
    exp record;
    upload record;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (NEW.file_id, NEW.workspace_id, NEW.expense_id, NEW.attached_by, NEW.attached_at)
           IS DISTINCT FROM
           (OLD.file_id, OLD.workspace_id, OLD.expense_id, OLD.attached_by, OLD.attached_at)
           OR OLD.detached_at IS NOT NULL OR NEW.detached_at IS NULL THEN
            RAISE EXCEPTION 'an attachment can only be detached once'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        NEW.detached_at := now();
        NEW.detached_by := me;
    ELSE
        NEW.attached_by := me;
        NEW.attached_at := now();
        NEW.detached_at := NULL;
        NEW.detached_by := NULL;
    END IF;

    SELECT e.id, e.group_id, e.status, e.created_by, e.current_revision_no INTO exp
    FROM qrza.expenses e WHERE e.id = NEW.expense_id AND e.workspace_id = NEW.workspace_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'expense not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT app.can_write_in_group(exp.group_id) THEN
        RAISE EXCEPTION 'not allowed to change attachments here'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'INSERT' AND exp.created_by <> me AND NOT EXISTS (
        SELECT 1 FROM qrza.expense_revisions r
        WHERE r.expense_id = exp.id AND r.revision_no = exp.current_revision_no
          AND (EXISTS (SELECT 1 FROM qrza.expense_payers p
                       WHERE p.revision_id = r.id AND p.user_id = me)
               OR EXISTS (SELECT 1 FROM qrza.expense_splits s
                          WHERE s.revision_id = r.id AND s.user_id = me))
    ) THEN
        RAISE EXCEPTION 'not allowed to change attachments here'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF exp.status <> 'active' THEN
        RAISE EXCEPTION 'the expense is reversed' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT app.group_is_writable(exp.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RETURN NEW;
    END IF;
{FILE_CHECK.format(purpose="expense_receipt")}
    PERFORM pg_advisory_xact_lock(
        hashtextextended('qrza.expense_attachments:' || NEW.expense_id::text, 0));
    IF (SELECT count(*) FROM qrza.expense_attachments a
        WHERE a.expense_id = NEW.expense_id AND a.detached_at IS NULL) >= {EXPENSE_LIMIT} THEN
        RAISE EXCEPTION 'attachment limit reached' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION app.guard_settlement_attachment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    stl record;
    upload record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'payment proof cannot be changed' USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.attached_by := app.current_user_id();
    NEW.attached_at := now();

    SELECT s.group_id, s.status, s.payer_user_id, s.recipient_user_id INTO stl
    FROM qrza.settlements s WHERE s.id = NEW.settlement_id AND s.workspace_id = NEW.workspace_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'settlement not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NEW.attached_by NOT IN (stl.payer_user_id, stl.recipient_user_id)
       OR app.member_role(NEW.workspace_id) IS NOT DISTINCT FROM 'viewer'
       OR NOT app.can_write_in_group(stl.group_id) THEN
        RAISE EXCEPTION 'not allowed to change attachments here'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF stl.status NOT IN ('pending', 'completed') THEN
        RAISE EXCEPTION 'the settlement is closed' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT app.group_is_writable(stl.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
{FILE_CHECK.format(purpose="settlement_proof")}
    PERFORM pg_advisory_xact_lock(
        hashtextextended('qrza.settlement_attachments:' || NEW.settlement_id::text, 0));
    IF (SELECT count(*) FROM qrza.settlement_attachments a
        WHERE a.settlement_id = NEW.settlement_id) >= {SETTLEMENT_LIMIT} THEN
        RAISE EXCEPTION 'attachment limit reached' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER guard_expense_attachment BEFORE INSERT OR UPDATE ON qrza.expense_attachments
    FOR EACH ROW EXECUTE FUNCTION app.guard_expense_attachment();
CREATE TRIGGER guard_settlement_attachment
    BEFORE INSERT OR UPDATE OR DELETE ON qrza.settlement_attachments
    FOR EACH ROW EXECUTE FUNCTION app.guard_settlement_attachment();
"""  # noqa: S608

# Who may read a file row: its uploader, or anyone who can see an active
# attachment of it (the attachment policies defer to the parent's visibility).
READ_FILE_SQL = """
CREATE FUNCTION app.can_read_file(fid uuid, uploader uuid, ws uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT ws = app.current_workspace() AND (
        (uploader = app.current_user_id() AND app.member_role(ws) IS NOT NULL)
        OR EXISTS (SELECT 1 FROM qrza.expense_attachments a
                   WHERE a.file_id = fid AND a.workspace_id = ws AND a.detached_at IS NULL)
        OR (app.member_role(ws) IS NOT NULL
            AND EXISTS (SELECT 1 FROM qrza.settlement_attachments a
                        WHERE a.file_id = fid AND a.workspace_id = ws))
    )
$$;
"""

OLD_READ_FILE_SQL = """
CREATE FUNCTION app.can_read_file(uploader uuid, ws uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT ws = app.current_workspace() AND uploader = app.current_user_id()
$$;
"""

POLICIES_SQL = """
CREATE POLICY expense_attachments_select ON qrza.expense_attachments FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        -- Detached rows stay visible only to who detached them: an UPDATE's new
        -- row must pass this policy too.
        AND (detached_at IS NULL OR detached_by = app.current_user_id())
        AND EXISTS (SELECT 1 FROM qrza.expenses e WHERE e.id = expense_id)
    );
CREATE POLICY expense_attachments_insert ON qrza.expense_attachments FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND attached_by = app.current_user_id()
        AND app.member_role(workspace_id) IN ('owner', 'admin', 'member')
    );
CREATE POLICY expense_attachments_update ON qrza.expense_attachments FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND detached_at IS NULL
        AND (attached_by = app.current_user_id() OR app.has_role(ARRAY['owner', 'admin']))
        AND EXISTS (
            SELECT 1 FROM qrza.expenses e
            WHERE e.id = expense_id AND app.can_write_in_group(e.group_id)
        )
    )
    WITH CHECK (workspace_id = app.current_workspace() AND detached_by = app.current_user_id());
CREATE POLICY settlement_attachments_select ON qrza.settlement_attachments FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.settlements s WHERE s.id = settlement_id)
    );
CREATE POLICY settlement_attachments_insert ON qrza.settlement_attachments FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND attached_by = app.current_user_id()
        AND app.member_role(workspace_id) IN ('owner', 'admin', 'member')
    );
"""

TRIGGER_FUNCTIONS = ("app.guard_expense_attachment()", "app.guard_settlement_attachment()")


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLES_SQL)
    for table in ("expense_attachments", "settlement_attachments"):
        op.execute(f"ALTER TABLE qrza.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _run(FUNCTIONS_SQL)
    for fn in TRIGGER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(POLICIES_SQL)
    op.execute("GRANT SELECT, INSERT ON qrza.expense_attachments TO qrza_app")
    op.execute("GRANT UPDATE (detached_at, detached_by) ON qrza.expense_attachments TO qrza_app")
    op.execute("GRANT SELECT, INSERT ON qrza.settlement_attachments TO qrza_app")
    _replace_read_file(READ_FILE_SQL, "app.can_read_file(uuid, uuid)", "uuid, uuid, uuid")
    op.execute(
        "CREATE POLICY files_select ON qrza.files FOR SELECT TO qrza_app"
        " USING (app.can_read_file(id, uploader_id, workspace_id))"
    )


def _replace_read_file(create: str, old: str, new_args: str) -> None:
    op.execute("DROP POLICY files_select ON qrza.files")
    op.execute(f"DROP FUNCTION {old}")
    _run(create)
    op.execute(f"REVOKE ALL ON FUNCTION app.can_read_file({new_args}) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION app.can_read_file({new_args}) TO qrza_app")


def downgrade() -> None:
    _replace_read_file(OLD_READ_FILE_SQL, "app.can_read_file(uuid, uuid, uuid)", "uuid, uuid")
    op.execute(
        "CREATE POLICY files_select ON qrza.files FOR SELECT TO qrza_app"
        " USING (app.can_read_file(uploader_id, workspace_id))"
    )
    op.execute("DROP TABLE qrza.settlement_attachments, qrza.expense_attachments")
    for fn in TRIGGER_FUNCTIONS:
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("ALTER TABLE qrza.files DROP CONSTRAINT uq_files_workspace_id_id")
