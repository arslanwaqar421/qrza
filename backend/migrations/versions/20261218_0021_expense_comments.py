"""Comments on expenses, and the ``comment`` notification category.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-18

``expense_comments`` holds one level of replies: a reply names a top-level
comment of the same expense (the composite foreign key keeps it on the same
expense, the guard refuses a reply to a reply). qrza_app deletes nothing, so
deleting is an update that sets ``deleted_at`` and clears ``body`` for good;
the row stays as a placeholder so threads keep their shape.

- Reading: whoever can see the expense (through the expenses policy, so
  oversight and external participants follow it).
- Posting: someone on the expense (its creator, or a payer or a split
  participant on its current revision) who can still write in its group, so
  never a Viewer, while the expense is active and its group writable.
- Editing: the author only, under the same conditions; only ``body`` changes
  (column privileges allow ``body``, ``edited_at`` and ``deleted_at``).
- Deleting: the author only, while they can see the expense and its group and
  workspace are not archived (archived means read-only, PRD 6.6 and 19); a
  reversed expense's comments can still be deleted. Once deleted, a comment
  never changes again (no edit, no un-delete).
- An author who is no longer on the expense's current revision (an edit took
  them off it) but is still in the group may still edit or delete their own
  comments: only their own words, and posting new ones needs them on it again.

The guard trigger runs as the caller, so it reads only rows the caller can
see, and sets the author and the times. ``notify_expense_comment`` tells the
expense's creator and the people on its current revision who are still active
in the group, never the author, in the ``comment`` category (in-app and push
on by default, email off). The notification says who commented on which
expense, never what they wrote.

Two changes to notifications come with it:

- ``app.is_external_participant(ws, g)`` lets the inbox and the delivery worker
  show an external participant (who is in no workspace) the notifications of a
  group while, and only while, they actively take part in that group as an
  external. Notifications with no group (role, ownership) stay for active
  members of the workspace only.
- ``notifications.sent_at``: when the delivery worker first sent the
  notification by push or email. A ``comment`` notification is held back from
  push and email only when an earlier one about the same expense was actually
  sent in the five minutes before it.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BODY_MAX = 2000

OLD_CATEGORIES = (
    "'expense_added', 'expense_changed', 'settlement_pending', 'settlement_confirmed',"
    " 'settlement_rejected', 'invitation', 'role_changed', 'ownership_transfer', 'security',"
    " 'recurring_failed'"
)
# In the order the code lists them (tests/unit/test_notification_categories.py).
CATEGORIES = (
    "'expense_added', 'expense_changed', 'comment', 'settlement_pending',"
    " 'settlement_confirmed', 'settlement_rejected', 'invitation', 'role_changed',"
    " 'ownership_transfer', 'security', 'recurring_failed'"
)
CATEGORY_CHECKS = {
    "notifications": "notifications_category_check",
    "notification_preferences": "notification_preferences_category_check",
}

TABLE_SQL = f"""
CREATE TABLE qrza.expense_comments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    expense_id uuid NOT NULL,
    author_id uuid NOT NULL REFERENCES qrza.users (id),
    parent_id uuid,
    body text,
    created_at timestamptz NOT NULL DEFAULT now(),
    edited_at timestamptz,
    deleted_at timestamptz,
    CONSTRAINT uq_expense_comments_expense_id UNIQUE (workspace_id, expense_id, id),
    CONSTRAINT fk_expense_comments_expense FOREIGN KEY (workspace_id, expense_id)
        REFERENCES qrza.expenses (workspace_id, id),
    CONSTRAINT fk_expense_comments_parent FOREIGN KEY (workspace_id, expense_id, parent_id)
        REFERENCES qrza.expense_comments (workspace_id, expense_id, id),
    CONSTRAINT ck_expense_comments_body CHECK (
        (deleted_at IS NULL) = (body IS NOT NULL)
        AND (body IS NULL OR char_length(body) BETWEEN 1 AND {BODY_MAX})
    ),
    CONSTRAINT ck_expense_comments_parent CHECK (parent_id <> id)
);
CREATE INDEX ix_expense_comments_expense ON qrza.expense_comments (expense_id, created_at, id);
"""

FUNCTIONS_SQL = """
CREATE FUNCTION app.guard_expense_comment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    me uuid := app.current_user_id();
    exp record;
    parent record;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (NEW.id, NEW.workspace_id, NEW.expense_id, NEW.author_id, NEW.parent_id,
            NEW.created_at)
           IS DISTINCT FROM
           (OLD.id, OLD.workspace_id, OLD.expense_id, OLD.author_id, OLD.parent_id,
            OLD.created_at) THEN
            RAISE EXCEPTION 'only the text of a comment can change'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF OLD.deleted_at IS NOT NULL THEN
            RAISE EXCEPTION 'the comment is deleted' USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.deleted_at IS NOT NULL THEN
            NEW.deleted_at := now();
            NEW.body := NULL;
            NEW.edited_at := OLD.edited_at;
            -- Archived groups and workspaces are read-only; a reversed expense
            -- still lets its authors take their words back.
            SELECT e.group_id INTO exp FROM qrza.expenses e
            WHERE e.id = NEW.expense_id AND e.workspace_id = NEW.workspace_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'expense not found' USING ERRCODE = 'no_data_found';
            END IF;
            IF NOT app.group_is_writable(exp.group_id) THEN
                RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END IF;
        NEW.edited_at := now();
    ELSE
        NEW.author_id := me;
        NEW.created_at := now();
        NEW.edited_at := NULL;
        NEW.deleted_at := NULL;
    END IF;

    -- New text, posted or edited: the expense must still take comments.
    SELECT e.id, e.group_id, e.status, e.created_by, e.current_revision_no INTO exp
    FROM qrza.expenses e WHERE e.id = NEW.expense_id AND e.workspace_id = NEW.workspace_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'expense not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT app.can_write_in_group(exp.group_id) THEN
        RAISE EXCEPTION 'not allowed to comment here' USING ERRCODE = 'insufficient_privilege';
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
    IF exp.created_by <> me AND NOT EXISTS (
        SELECT 1 FROM qrza.expense_revisions r
        WHERE r.expense_id = exp.id AND r.revision_no = exp.current_revision_no
          AND (EXISTS (SELECT 1 FROM qrza.expense_payers p
                       WHERE p.revision_id = r.id AND p.user_id = me)
               OR EXISTS (SELECT 1 FROM qrza.expense_splits s
                          WHERE s.revision_id = r.id AND s.user_id = me))
    ) THEN
        RAISE EXCEPTION 'not allowed to comment here' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.parent_id IS NOT NULL THEN
        SELECT c.parent_id, c.deleted_at INTO parent FROM qrza.expense_comments c
        WHERE c.id = NEW.parent_id AND c.expense_id = NEW.expense_id
          AND c.workspace_id = NEW.workspace_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'parent comment not found' USING ERRCODE = 'no_data_found';
        END IF;
        IF parent.parent_id IS NOT NULL THEN
            RAISE EXCEPTION 'a reply cannot be replied to' USING ERRCODE = 'check_violation';
        END IF;
        IF parent.deleted_at IS NOT NULL THEN
            RAISE EXCEPTION 'the comment is deleted' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;

-- Runs as the caller, like the other notify_* triggers (migration 0017).
CREATE FUNCTION app.notify_expense_comment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
    actor_name text;
    exp record;
    v_title text;
BEGIN
    IF actor IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RETURN NULL;
    END IF;
    SELECT e.group_id, e.created_by, e.current_revision_no INTO exp
    FROM qrza.expenses e WHERE e.id = NEW.expense_id;
    SELECT r.title INTO v_title FROM qrza.expense_revisions r
    WHERE r.expense_id = NEW.expense_id AND r.kind <> 'reversal'
    ORDER BY r.revision_no DESC LIMIT 1;
    SELECT left(u.display_name, 60) INTO actor_name FROM qrza.users u WHERE u.id = actor;
    actor_name := coalesce(actor_name, 'Someone');
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body,
                                    entity_type, entity_id, data)
    SELECT people.user_id, NEW.workspace_id, 'comment', 'New comment',
           format('%s commented on "%s"', actor_name, left(v_title, 60)),
           'expense', NEW.expense_id,
           jsonb_build_object('group_id', exp.group_id, 'comment_id', NEW.id,
                              'actor_name', actor_name)
    FROM (
        SELECT exp.created_by AS user_id
        UNION
        SELECT p.user_id FROM qrza.expense_payers p
        JOIN qrza.expense_revisions r ON r.id = p.revision_id
        WHERE r.expense_id = NEW.expense_id AND r.revision_no = exp.current_revision_no
        UNION
        SELECT s.user_id FROM qrza.expense_splits s
        JOIN qrza.expense_revisions r ON r.id = s.revision_id
        WHERE r.expense_id = NEW.expense_id AND r.revision_no = exp.current_revision_no
    ) people
    WHERE people.user_id <> actor
      AND EXISTS (
          SELECT 1 FROM qrza.group_participants gp
          WHERE gp.group_id = exp.group_id AND gp.user_id = people.user_id
            AND gp.status = 'active'
      );
    RETURN NULL;
END $$;

CREATE TRIGGER guard_expense_comment BEFORE INSERT OR UPDATE ON qrza.expense_comments
    FOR EACH ROW EXECUTE FUNCTION app.guard_expense_comment();
CREATE TRIGGER notify_expense_comment AFTER INSERT ON qrza.expense_comments
    FOR EACH ROW EXECUTE FUNCTION app.notify_expense_comment();
"""

POLICIES_SQL = """
CREATE POLICY expense_comments_select ON qrza.expense_comments FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.expenses e WHERE e.id = expense_id)
    );
CREATE POLICY expense_comments_insert ON qrza.expense_comments FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND author_id = app.current_user_id()
        AND EXISTS (
            SELECT 1 FROM qrza.expenses e
            WHERE e.id = expense_id AND app.can_write_in_group(e.group_id)
        )
    );
CREATE POLICY expense_comments_update ON qrza.expense_comments FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND author_id = app.current_user_id()
        AND EXISTS (SELECT 1 FROM qrza.expenses e WHERE e.id = expense_id)
    )
    WITH CHECK (workspace_id = app.current_workspace() AND author_id = app.current_user_id());
"""

TRIGGER_FUNCTIONS = ("app.guard_expense_comment()", "app.notify_expense_comment()")

# An external participant is in no workspace, so the inbox's "active member of
# the notification's workspace" test needs this to show them their own
# notifications of a group (a comment on an expense they share, say). It answers
# only for the caller, and only while their external participation in that group
# of that workspace is active: a former member who comes back as an external in
# one group sees none of the other groups' notifications.
PARTICIPANT_FN = "app.is_external_participant(uuid, uuid)"
PARTICIPANT_SQL = """
CREATE FUNCTION app.is_external_participant(ws uuid, g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.group_participants p
        WHERE p.workspace_id = ws
          AND p.group_id = g
          AND p.user_id = app.current_user_id()
          AND p.status = 'active'
          AND p.participant_type = 'external'
    )
$$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _categories(allowed: str) -> None:
    for table, name in CATEGORY_CHECKS.items():
        op.execute(f"ALTER TABLE qrza.{table} DROP CONSTRAINT {name}")
        op.execute(
            f"ALTER TABLE qrza.{table} ADD CONSTRAINT {name} CHECK (category IN ({allowed}))"
        )


def upgrade() -> None:
    _categories(CATEGORIES)
    _run(TABLE_SQL)
    op.execute("ALTER TABLE qrza.expense_comments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE qrza.expense_comments FORCE ROW LEVEL SECURITY")
    _run(FUNCTIONS_SQL)
    for fn in TRIGGER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(POLICIES_SQL)
    # Same pattern as 0009: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(PARTICIPANT_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {PARTICIPANT_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PARTICIPANT_FN} TO qrza_app")
    op.execute(f"ALTER FUNCTION {PARTICIPANT_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    # Set by the delivery worker, as the recipient (notifications_update).
    op.execute("ALTER TABLE qrza.notifications ADD COLUMN sent_at timestamptz")
    op.execute("GRANT UPDATE (sent_at) ON qrza.notifications TO qrza_app")
    # Comments are not for reports, so qrza_readonly gets nothing.
    op.execute("GRANT SELECT, INSERT ON qrza.expense_comments TO qrza_app")
    op.execute("GRANT UPDATE (body, edited_at, deleted_at) ON qrza.expense_comments TO qrza_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (sent_at) ON qrza.notifications FROM qrza_app")
    op.execute("ALTER TABLE qrza.notifications DROP COLUMN sent_at")
    op.execute(f"DROP FUNCTION {PARTICIPANT_FN}")
    op.execute("DROP TABLE qrza.expense_comments")
    for fn in TRIGGER_FUNCTIONS:
        op.execute(f"DROP FUNCTION {fn}")
    # The owner is subject to forced RLS too: lift it for these deletes, inside
    # this transaction.
    for table in CATEGORY_CHECKS:
        op.execute(f"ALTER TABLE qrza.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM qrza.{table} WHERE category = 'comment'")  # noqa: S608
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _categories(OLD_CATEGORIES)
