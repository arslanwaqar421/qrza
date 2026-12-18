"""In-app notifications and notification preferences.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-18

``notifications`` is each user's inbox; ``notification_preferences`` holds the
category x channel choices a user changed from the defaults (no row: the
default). A user reads, marks read and edits only their own rows, with or
without a workspace in context.

Notifications for other people are written only by triggers on the tables whose
changes they report, in the actor's transaction and as the actor (no definer):

- ``notify_expense`` (deferred to commit, on ``expense_revisions``, when the
  payers and splits are in): the people paying or sharing in the new revision
  or the one it replaces who are still active in the group.
- ``notify_settlement`` (``settlements``): a pending payment to its recipient; a
  payment recorded as completed to the other party; a confirmation or rejection
  to the payer.
- ``notify_ownership_transfer`` (``ownership_transfers``): an offer to its
  target; an acceptance or decline to the Owner who offered.
- ``notify_role_change`` (``workspace_members``): the member whose role changed
  (not through an ownership transfer, which has its own notification).

``notifications_insert`` admits a row only from inside a trigger
(``pg_trigger_depth() > 0``), for the current workspace and never for the
actor. A statement a client sends runs outside any trigger, and only these
functions insert here, so every row's recipient and text come from the server.
Text is plain (never markup), built from fixed templates; the names and titles
in it are cut to 60 characters, and only facts the recipient can already see go
in. ``data.actor_name`` repeats the actor's name so a client can style it apart
from the template. Each trigger returns early unless the row is in the
workspace in context, so a notification can never abort the change it reports.

Old rows are not deleted yet: qrza_app (the API and the workers) has no DELETE
here, and a retention job needs a maintenance role of its own.

Which channels deliver a notification is decided when it is read or sent, from
the recipient's preferences at that time: the inbox leaves out categories the
user turned off for in_app, and push and email delivery (a later change) will
read the same table. ``ck_notification_preferences_mandatory`` keeps the
mandatory categories (ownership_transfer, security) on.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0017"
down_revision: str | Sequence[str] | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORIES = (
    "'expense_added', 'expense_changed', 'settlement_pending', 'settlement_confirmed',"
    " 'settlement_rejected', 'invitation', 'role_changed', 'ownership_transfer', 'security',"
    " 'recurring_failed'"
)

TABLES_SQL = f"""
CREATE TABLE qrza.notifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    workspace_id uuid REFERENCES qrza.workspaces (id),
    category text NOT NULL CHECK (category IN ({CATEGORIES})),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 300),
    entity_type text
        CHECK (entity_type IN ('expense', 'settlement', 'ownership_transfer', 'workspace')),
    entity_id uuid,
    data jsonb NOT NULL DEFAULT '{{}}'
        CHECK (jsonb_typeof(data) = 'object' AND octet_length(data::text) <= 1000),
    read_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_notifications_entity CHECK ((entity_type IS NULL) = (entity_id IS NULL))
);
CREATE INDEX ix_notifications_user_created
    ON qrza.notifications (user_id, created_at DESC, id DESC);
CREATE INDEX ix_notifications_user_unread ON qrza.notifications (user_id)
    WHERE read_at IS NULL;

CREATE TABLE qrza.notification_preferences (
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    category text NOT NULL CHECK (category IN ({CATEGORIES})),
    channel text NOT NULL CHECK (channel IN ('in_app', 'push', 'email')),
    enabled boolean NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, category, channel),
    CONSTRAINT ck_notification_preferences_mandatory
        CHECK (enabled OR category NOT IN ('ownership_transfer', 'security'))
);
"""

# Each runs as the caller: it reads only what the actor can see, and its insert
# passes notifications_insert only because it runs inside a trigger.
INVOKER_SQL = """
CREATE FUNCTION app.notify_expense() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
    actor_name text;
    v_group uuid;
    v_category text := 'expense_changed';
    v_title text;
    v_body text;
    v_what text := format('"%s"', left(NEW.title, 60));
BEGIN
    IF actor IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RETURN NULL;
    END IF;
    SELECT e.group_id INTO v_group FROM qrza.expenses e WHERE e.id = NEW.expense_id;
    SELECT left(u.display_name, 60) INTO actor_name FROM qrza.users u WHERE u.id = actor;
    actor_name := coalesce(actor_name, 'Someone');
    IF NEW.kind = 'original' THEN
        v_category := 'expense_added';
        v_title := 'New expense';
        v_body := format('%s added %s: %s %s', actor_name, v_what, NEW.currency, NEW.amount);
    ELSIF NEW.kind = 'reversal' THEN
        v_title := 'Expense reversed';
        v_body := format('%s reversed %s', actor_name, v_what);
    ELSE
        v_title := 'Expense changed';
        v_body := format('%s changed %s: now %s %s', actor_name, v_what, NEW.currency,
                         NEW.amount);
    END IF;
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body,
                                    entity_type, entity_id, data)
    SELECT people.user_id, NEW.workspace_id, v_category, v_title, v_body,
           'expense', NEW.expense_id,
           jsonb_build_object('group_id', v_group, 'actor_name', actor_name)
    FROM (
        SELECT p.user_id FROM qrza.expense_payers p
        JOIN qrza.expense_revisions r ON r.id = p.revision_id
        WHERE r.expense_id = NEW.expense_id
          AND r.revision_no IN (NEW.revision_no, NEW.revision_no - 1)
        UNION
        SELECT s.user_id FROM qrza.expense_splits s
        JOIN qrza.expense_revisions r ON r.id = s.revision_id
        WHERE r.expense_id = NEW.expense_id
          AND r.revision_no IN (NEW.revision_no, NEW.revision_no - 1)
    ) people
    WHERE people.user_id <> actor
      AND EXISTS (
          SELECT 1 FROM qrza.group_participants gp
          WHERE gp.group_id = v_group AND gp.user_id = people.user_id
            AND gp.status = 'active'
      );
    RETURN NULL;
END $$;

CREATE FUNCTION app.notify_settlement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
    actor_name text;
    v_to uuid := NEW.payer_user_id;
    v_category text := 'settlement_confirmed';
    v_title text;
    v_body text;
    v_amount text := format('%s %s', NEW.currency, NEW.amount);
BEGIN
    IF actor IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR (TG_OP = 'UPDATE' AND OLD.status = NEW.status) THEN
        RETURN NULL;
    END IF;
    SELECT left(u.display_name, 60) INTO actor_name FROM qrza.users u WHERE u.id = actor;
    actor_name := coalesce(actor_name, 'Someone');
    IF TG_OP = 'INSERT' AND NEW.status = 'pending' THEN
        v_to := NEW.recipient_user_id;
        v_category := 'settlement_pending';
        v_title := 'Payment to confirm';
        v_body := format('%s says they paid you %s. Confirm or reject it.', actor_name,
                         v_amount);
    ELSIF TG_OP = 'INSERT' AND NEW.status = 'completed' THEN
        v_title := 'Payment recorded';
        IF actor = NEW.payer_user_id THEN
            v_to := NEW.recipient_user_id;
            v_body := format('%s paid you %s', actor_name, v_amount);
        ELSE
            v_body := format('%s recorded your payment of %s', actor_name, v_amount);
        END IF;
    ELSIF TG_OP = 'UPDATE' AND NEW.status = 'completed' THEN
        v_title := 'Payment confirmed';
        v_body := format('%s confirmed your payment of %s', actor_name, v_amount);
    ELSIF TG_OP = 'UPDATE' AND NEW.status = 'rejected' THEN
        v_category := 'settlement_rejected';
        v_title := 'Payment rejected';
        v_body := format('%s rejected your payment of %s', actor_name, v_amount);
    ELSE
        RETURN NULL;
    END IF;
    IF v_to = actor THEN
        RETURN NULL;
    END IF;
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body,
                                    entity_type, entity_id, data)
    VALUES (v_to, NEW.workspace_id, v_category, v_title, v_body, 'settlement', NEW.id,
            jsonb_build_object('group_id', NEW.group_id, 'actor_name', actor_name));
    RETURN NULL;
END $$;

CREATE FUNCTION app.notify_ownership_transfer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
    actor_name text;
    v_workspace text;
    v_to uuid := NEW.from_user_id;
    v_title text;
    v_body text;
BEGIN
    IF actor IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RETURN NULL;
    END IF;
    SELECT left(u.display_name, 60) INTO actor_name FROM qrza.users u WHERE u.id = actor;
    actor_name := coalesce(actor_name, 'Someone');
    SELECT left(w.name, 60) INTO v_workspace FROM qrza.workspaces w
    WHERE w.id = NEW.workspace_id;
    v_workspace := coalesce(v_workspace, 'a workspace');
    IF TG_OP = 'INSERT' THEN
        v_to := NEW.to_user_id;
        v_title := 'Ownership offered';
        v_body := format('%s offered you ownership of %s', actor_name, v_workspace);
    ELSIF OLD.status = 'pending' AND NEW.status = 'accepted' THEN
        v_title := 'Ownership accepted';
        v_body := format('%s accepted ownership of %s', actor_name, v_workspace);
    ELSIF OLD.status = 'pending' AND NEW.status = 'declined' THEN
        v_title := 'Ownership declined';
        v_body := format('%s declined ownership of %s', actor_name, v_workspace);
    ELSE
        RETURN NULL;
    END IF;
    IF v_to = actor THEN
        RETURN NULL;
    END IF;
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body,
                                    entity_type, entity_id, data)
    VALUES (v_to, NEW.workspace_id, 'ownership_transfer', v_title, v_body,
            'ownership_transfer', NEW.id, jsonb_build_object('actor_name', actor_name));
    RETURN NULL;
END $$;

CREATE FUNCTION app.notify_role_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
    actor_name text;
    v_workspace text;
BEGIN
    IF actor IS NULL OR actor = NEW.user_id
       OR NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RETURN NULL;
    END IF;
    SELECT left(u.display_name, 60) INTO actor_name FROM qrza.users u WHERE u.id = actor;
    actor_name := coalesce(actor_name, 'Someone');
    SELECT left(w.name, 60) INTO v_workspace FROM qrza.workspaces w
    WHERE w.id = NEW.workspace_id;
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body,
                                    entity_type, entity_id, data)
    VALUES (NEW.user_id, NEW.workspace_id, 'role_changed', 'Role changed',
            format('%s made you %s in %s', actor_name,
                   CASE NEW.role WHEN 'admin' THEN 'an Admin' WHEN 'member' THEN 'a Member'
                                 ELSE 'a Viewer' END,
                   coalesce(v_workspace, 'a workspace')),
            'workspace', NEW.workspace_id,
            jsonb_build_object('role', NEW.role, 'actor_name', actor_name));
    RETURN NULL;
END $$;
"""

INVOKER_FUNCTIONS = (
    "app.notify_expense()",
    "app.notify_settlement()",
    "app.notify_ownership_transfer()",
    "app.notify_role_change()",
)

TRIGGERS_SQL = """
CREATE CONSTRAINT TRIGGER notify_expense AFTER INSERT ON qrza.expense_revisions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.notify_expense();
CREATE TRIGGER notify_settlement AFTER INSERT OR UPDATE ON qrza.settlements
    FOR EACH ROW EXECUTE FUNCTION app.notify_settlement();
CREATE TRIGGER notify_ownership_transfer AFTER INSERT OR UPDATE ON qrza.ownership_transfers
    FOR EACH ROW EXECUTE FUNCTION app.notify_ownership_transfer();
CREATE TRIGGER notify_role_change AFTER UPDATE OF role ON qrza.workspace_members
    FOR EACH ROW
    WHEN (OLD.role IS DISTINCT FROM NEW.role AND OLD.status = 'active'
          AND NEW.status = 'active' AND 'owner' NOT IN (OLD.role, NEW.role))
    EXECUTE FUNCTION app.notify_role_change();
"""

POLICIES_SQL = """
CREATE POLICY notifications_select ON qrza.notifications FOR SELECT
    USING (user_id = app.current_user_id());
CREATE POLICY notifications_update ON qrza.notifications FOR UPDATE
    USING (user_id = app.current_user_id())
    WITH CHECK (user_id = app.current_user_id());
-- Only the notify_* triggers reach this: no statement a client sends runs at a
-- trigger depth above zero. That holds only while qrza_app cannot create its own
-- trigger or function (no TEMP on the database, no CREATE on any schema), which
-- tests/integration/test_database_roles.py checks.
CREATE POLICY notifications_insert ON qrza.notifications FOR INSERT TO qrza_app
    WITH CHECK (
        pg_trigger_depth() > 0
        AND workspace_id = app.current_workspace()
        AND user_id <> app.current_user_id()
    );

CREATE POLICY own_rows ON qrza.notification_preferences FOR ALL
    USING (user_id = app.current_user_id())
    WITH CHECK (user_id = app.current_user_id());
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLES_SQL)
    for table in ("notifications", "notification_preferences"):
        op.execute(f"ALTER TABLE qrza.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _run(POLICIES_SQL)
    _run(INVOKER_SQL)
    for fn in INVOKER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(TRIGGERS_SQL)
    # Reports have no user, so qrza_readonly gets nothing. Marking read is the only
    # change to a notification; preferences are upserted, never deleted.
    op.execute("GRANT SELECT, INSERT ON qrza.notifications TO qrza_app")
    op.execute("GRANT UPDATE (read_at) ON qrza.notifications TO qrza_app")
    op.execute("GRANT SELECT, INSERT ON qrza.notification_preferences TO qrza_app")
    op.execute("GRANT UPDATE (enabled, updated_at) ON qrza.notification_preferences TO qrza_app")


def downgrade() -> None:
    op.execute("DROP TRIGGER notify_role_change ON qrza.workspace_members")
    op.execute("DROP TRIGGER notify_ownership_transfer ON qrza.ownership_transfers")
    op.execute("DROP TRIGGER notify_settlement ON qrza.settlements")
    op.execute("DROP TRIGGER notify_expense ON qrza.expense_revisions")
    for fn in reversed(INVOKER_FUNCTIONS):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP TABLE qrza.notification_preferences")
    op.execute("DROP TABLE qrza.notifications")
