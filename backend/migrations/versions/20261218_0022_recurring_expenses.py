"""Recurring expenses: templates that post an expense on a schedule.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-18

``recurring_expenses`` holds a template (the create-expense body without its
date, validated by the API) and a schedule: ``rule`` (daily, weekly, monthly,
yearly) every ``interval_count`` periods from ``start_date``, until
``end_date`` if set. ``next_occurrence`` is the first date not yet handled;
``skipped_dates`` (at most 24) are occurrences to leave out. Dates are UTC days.

- Reading: whoever can see the group, and the creator always (so the worker,
  acting only as the creator, can still pause a template whose creator lost
  access; the API answers by group access).
- Adding: a participant who can write in the group (never a Viewer), while the
  group is writable, with a start date from yesterday to a year ahead (UTC days;
  it is first due on that date, with nothing skipped); at most 50 templates that
  have not ended per group, 10 per creator in a group, 30 per creator in a
  workspace and 200 per workspace (``app.recurring_workspace_full``, a
  read-only SECURITY DEFINER count, since a member cannot see every group's).
- Changing: the creator, or an Owner or Admin, who can write in the group, while
  it is writable. Only the creator changes the template and the schedule (every
  occurrence is posted in their name) or counts failures; an Owner or Admin may
  pause, resume, skip and end it. ``next_occurrence`` never moves back past
  today. A creator who can no longer write there (or whose group is archived)
  may only stop it: pause or end it and record a failure. An ended template
  never changes again. The guard sets the author, the times and
  ``version`` (bumped when anything a client sees changes, not when only
  ``next_occurrence`` moves).

``recurring_occurrences`` links each expense a template posted to its date; its
key keeps one expense per template and date, so a rerun never posts twice. Only
the template's creator links, an expense they created, while it is active.

The worker finds due templates with ``app.due_recurring_expenses`` (read-only,
SECURITY DEFINER, ids only; at most 20 per workspace per call, taken in turns
across workspaces, so no workspace holds up the others), then acts in each template's workspace as its
creator, under row-level security. After three failures in a row it pauses the
template; ``notify_recurring_failed`` (as the caller, like the other notify_*
triggers) then tells the creator. That notification goes to the actor
themselves, so ``notifications_insert`` admits a recipient equal to the actor
for this one category only.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0022"
down_revision: str | Sequence[str] | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_PER_GROUP = 50
MAX_PER_CREATOR = 10
MAX_PER_CREATOR_IN_WORKSPACE = 30
MAX_PER_WORKSPACE = 200
MAX_SKIPS = 24
# Due templates per workspace that one call of the due function returns.
DUE_PER_WORKSPACE = 20

TABLES_SQL = f"""
CREATE TABLE qrza.recurring_expenses (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    group_id uuid NOT NULL,
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    template jsonb NOT NULL
        CHECK (jsonb_typeof(template) = 'object' AND octet_length(template::text) <= 16000),
    rule text NOT NULL CHECK (rule IN ('daily', 'weekly', 'monthly', 'yearly')),
    interval_count smallint NOT NULL CHECK (interval_count BETWEEN 1 AND 12),
    start_date date NOT NULL,
    end_date date,
    next_occurrence date NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'ended')),
    skipped_dates date[] NOT NULL DEFAULT '{{}}'
        CHECK (cardinality(skipped_dates) <= {MAX_SKIPS}),
    failure_count smallint NOT NULL DEFAULT 0 CHECK (failure_count BETWEEN 0 AND 3),
    last_error_code text CHECK (last_error_code ~ '^[a-z_]{{1,40}}$'),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_recurring_expenses_workspace_id UNIQUE (workspace_id, id),
    CONSTRAINT fk_recurring_expenses_group FOREIGN KEY (workspace_id, group_id)
        REFERENCES qrza.groups (workspace_id, id),
    CONSTRAINT ck_recurring_expenses_dates CHECK (
        (end_date IS NULL OR end_date >= start_date) AND next_occurrence >= start_date
    )
);
CREATE INDEX ix_recurring_expenses_group ON qrza.recurring_expenses (group_id, created_at, id);
CREATE INDEX ix_recurring_expenses_due ON qrza.recurring_expenses (next_occurrence)
    WHERE status = 'active';

CREATE TABLE qrza.recurring_occurrences (
    workspace_id uuid NOT NULL,
    recurring_expense_id uuid NOT NULL,
    occurrence_date date NOT NULL,
    expense_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (recurring_expense_id, occurrence_date),
    CONSTRAINT uq_recurring_occurrences_expense UNIQUE (expense_id),
    CONSTRAINT fk_recurring_occurrences_template FOREIGN KEY (workspace_id, recurring_expense_id)
        REFERENCES qrza.recurring_expenses (workspace_id, id),
    CONSTRAINT fk_recurring_occurrences_expense FOREIGN KEY (workspace_id, expense_id)
        REFERENCES qrza.expenses (workspace_id, id)
);
"""

# Both run as the caller.
FUNCTIONS_SQL = f"""
CREATE FUNCTION app.guard_recurring_expense() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
            RAISE EXCEPTION 'group not found' USING ERRCODE = 'no_data_found';
        END IF;
        IF NOT app.can_write_in_group(NEW.group_id) THEN
            RAISE EXCEPTION 'not allowed to add recurring expenses here'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        -- Same slack as the API: a day behind UTC at most, a year ahead.
        IF NEW.start_date < ((now() AT TIME ZONE 'UTC') - interval '12 hours')::date
           OR NEW.start_date > (now() AT TIME ZONE 'UTC')::date + 366 THEN
            RAISE EXCEPTION 'the start date is out of range' USING ERRCODE = 'check_violation';
        END IF;
        -- One lock per workspace serialises the counts below (the group's too).
        PERFORM pg_advisory_xact_lock(
            hashtextextended('recurring-workspace:' || NEW.workspace_id::text, 0));
        IF (SELECT count(*) FROM qrza.recurring_expenses r
            WHERE r.group_id = NEW.group_id AND r.status <> 'ended') >= {MAX_PER_GROUP} THEN
            RAISE EXCEPTION 'too many recurring expenses in this group'
                USING ERRCODE = 'check_violation';
        END IF;
        IF (SELECT count(*) FROM qrza.recurring_expenses r
            WHERE r.group_id = NEW.group_id AND r.created_by = app.current_user_id()
              AND r.status <> 'ended') >= {MAX_PER_CREATOR} THEN
            RAISE EXCEPTION 'too many recurring expenses of yours in this group'
                USING ERRCODE = 'check_violation';
        END IF;
        IF (SELECT count(*) FROM qrza.recurring_expenses r
            WHERE r.workspace_id = NEW.workspace_id AND r.created_by = app.current_user_id()
              AND r.status <> 'ended') >= {MAX_PER_CREATOR_IN_WORKSPACE} THEN
            RAISE EXCEPTION 'too many recurring expenses of yours in this workspace'
                USING ERRCODE = 'check_violation';
        END IF;
        IF app.recurring_workspace_full() THEN
            RAISE EXCEPTION 'too many recurring expenses in this workspace'
                USING ERRCODE = 'check_violation';
        END IF;
        NEW.created_by := app.current_user_id();
        NEW.next_occurrence := NEW.start_date;
        NEW.skipped_dates := '{{}}';
        NEW.status := 'active';
        NEW.failure_count := 0;
        NEW.last_error_code := NULL;
        NEW.version := 1;
        NEW.created_at := now();
        NEW.updated_at := now();
        RETURN NEW;
    END IF;

    IF (NEW.id, NEW.workspace_id, NEW.group_id, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.group_id, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'only the template and schedule of a recurring expense can change'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'ended' THEN
        RAISE EXCEPTION 'the recurring expense has ended' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT (app.can_write_in_group(NEW.group_id) AND app.group_is_writable(NEW.group_id))
       AND ((NEW.template, NEW.rule, NEW.interval_count, NEW.start_date, NEW.end_date,
             NEW.skipped_dates)
            IS DISTINCT FROM
            (OLD.template, OLD.rule, OLD.interval_count, OLD.start_date, OLD.end_date,
             OLD.skipped_dates)
            OR NEW.status NOT IN (OLD.status, 'paused', 'ended')
            OR NEW.next_occurrence < OLD.next_occurrence) THEN
        IF app.can_access_group(NEW.group_id) AND NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        RAISE EXCEPTION 'not allowed to change this recurring expense'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- Others (an Owner or Admin) pause, resume, skip and end; a resume clears
    -- the failures. What is posted, when, and the failure count are the creator's.
    IF OLD.created_by IS DISTINCT FROM app.current_user_id()
       AND ((NEW.template, NEW.rule, NEW.interval_count, NEW.start_date, NEW.end_date)
            IS DISTINCT FROM
            (OLD.template, OLD.rule, OLD.interval_count, OLD.start_date, OLD.end_date)
            OR ((NEW.failure_count, NEW.last_error_code)
                IS DISTINCT FROM (OLD.failure_count, OLD.last_error_code)
                AND NOT (OLD.status = 'paused' AND NEW.status <> 'paused'
                         AND NEW.failure_count = 0 AND NEW.last_error_code IS NULL))) THEN
        RAISE EXCEPTION 'only its creator can change what a recurring expense posts'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- Moving back would post past dates again; a resume or a change of
    -- schedule starts again from today at the earliest.
    IF NEW.next_occurrence < least(OLD.next_occurrence, (now() AT TIME ZONE 'UTC')::date) THEN
        RAISE EXCEPTION 'the next occurrence cannot move back'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.version := OLD.version;
    IF (NEW.template, NEW.rule, NEW.interval_count, NEW.start_date, NEW.end_date, NEW.status,
        NEW.skipped_dates)
       IS DISTINCT FROM
       (OLD.template, OLD.rule, OLD.interval_count, OLD.start_date, OLD.end_date, OLD.status,
        OLD.skipped_dates) THEN
        NEW.version := OLD.version + 1;
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END $$;

CREATE FUNCTION app.notify_recurring_failed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF app.current_user_id() IS NULL
       OR NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RETURN NULL;
    END IF;
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body, data)
    VALUES (NEW.created_by, NEW.workspace_id, 'recurring_failed', 'Recurring expense paused',
            format('"%s" could not be added three times in a row, so it is paused.'
                   ' Check it, then resume it.',
                   left(coalesce(NEW.template ->> 'title', 'A recurring expense'), 60)),
            jsonb_build_object('group_id', NEW.group_id, 'recurring_expense_id', NEW.id));
    RETURN NULL;
END $$;

CREATE TRIGGER guard_recurring_expense BEFORE INSERT OR UPDATE ON qrza.recurring_expenses
    FOR EACH ROW EXECUTE FUNCTION app.guard_recurring_expense();
CREATE TRIGGER notify_recurring_failed AFTER UPDATE OF failure_count ON qrza.recurring_expenses
    FOR EACH ROW
    WHEN (OLD.failure_count < 3 AND NEW.failure_count >= 3 AND NEW.status = 'paused')
    EXECUTE FUNCTION app.notify_recurring_failed();
"""  # noqa: S608

TRIGGER_FUNCTIONS = ("app.guard_recurring_expense()", "app.notify_recurring_failed()")

# For the worker only: which active templates are due, across workspaces. It
# returns ids and the creator, never the template, and reads nothing else; a
# session acting as a user gets nothing. Fair between workspaces: at most
# DUE_PER_WORKSPACE each, taken in turns (every workspace's oldest due first,
# then every workspace's second, ...), so one busy workspace cannot crowd out
# the rest.
DUE_FN = "app.due_recurring_expenses(integer)"
# For the guard: whether the current workspace already holds MAX_PER_WORKSPACE
# templates that have not ended. A member cannot see every group's, so the guard
# (run as the caller) asks this read-only definer, which answers only yes or no
# and only for the caller's own workspace.
FULL_FN = "app.recurring_workspace_full()"
DUE_SQL = f"""
CREATE FUNCTION app.due_recurring_expenses(p_limit integer)
RETURNS TABLE (id uuid, workspace_id uuid, created_by uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT d.id, d.workspace_id, d.created_by FROM (
        SELECT r.id, r.workspace_id, r.created_by, r.next_occurrence,
               row_number() OVER (PARTITION BY r.workspace_id
                                  ORDER BY r.next_occurrence, r.id) AS turn
        FROM qrza.recurring_expenses r
        WHERE app.current_user_id() IS NULL
          AND r.status = 'active' AND r.next_occurrence <= (now() AT TIME ZONE 'UTC')::date
    ) d
    WHERE d.turn <= {DUE_PER_WORKSPACE}
    ORDER BY d.turn, d.next_occurrence, d.id
    LIMIT least(greatest(coalesce(p_limit, 0), 0), 1000)
$$;

CREATE FUNCTION app.recurring_workspace_full() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT count(*) >= {MAX_PER_WORKSPACE} FROM qrza.recurring_expenses r
    WHERE r.workspace_id = app.current_workspace() AND r.status <> 'ended'
$$;
"""  # noqa: S608

POLICIES_SQL = """
CREATE POLICY recurring_expenses_select ON qrza.recurring_expenses FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND (app.can_access_group(group_id) OR created_by = app.current_user_id())
    );
CREATE POLICY recurring_expenses_insert ON qrza.recurring_expenses FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND app.can_write_in_group(group_id)
    );
CREATE POLICY recurring_expenses_update ON qrza.recurring_expenses FOR UPDATE TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND ((app.can_write_in_group(group_id) AND app.can_edit_expense(created_by))
             OR created_by = app.current_user_id())
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND ((app.can_write_in_group(group_id) AND app.can_edit_expense(created_by))
             OR created_by = app.current_user_id())
    );

CREATE POLICY recurring_occurrences_select ON qrza.recurring_occurrences FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.recurring_expenses r
                    WHERE r.id = recurring_occurrences.recurring_expense_id)
    );
CREATE POLICY recurring_occurrences_insert ON qrza.recurring_occurrences FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.recurring_expenses r
                    JOIN qrza.expenses e
                      ON e.workspace_id = r.workspace_id AND e.group_id = r.group_id
                    WHERE r.id = recurring_occurrences.recurring_expense_id
                      AND r.workspace_id = recurring_occurrences.workspace_id
                      AND r.created_by = app.current_user_id() AND r.status = 'active'
                      AND e.id = recurring_occurrences.expense_id
                      AND e.created_by = app.current_user_id())
    );

ALTER POLICY notifications_insert ON qrza.notifications
    WITH CHECK (
        pg_trigger_depth() > 0
        AND workspace_id = app.current_workspace()
        AND (user_id <> app.current_user_id() OR category = 'recurring_failed')
        AND actor_user_id = app.current_user_id()
    );
"""

PREVIOUS_NOTIFICATIONS_INSERT = """
ALTER POLICY notifications_insert ON qrza.notifications
    WITH CHECK (
        pg_trigger_depth() > 0
        AND workspace_id = app.current_workspace()
        AND user_id <> app.current_user_id()
        AND actor_user_id = app.current_user_id()
    );
"""

UPDATABLE = (
    "template, rule, interval_count, start_date, end_date, next_occurrence, status,"
    " skipped_dates, failure_count, last_error_code"
)


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLES_SQL)
    for table in ("recurring_expenses", "recurring_occurrences"):
        op.execute(f"ALTER TABLE qrza.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _run(FUNCTIONS_SQL)
    for fn in TRIGGER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    _run(POLICIES_SQL)

    op.execute("GRANT SELECT ON qrza.recurring_expenses TO qrza_policy")
    # As in 0016: qrza_policy needs CREATE on the schema only to take ownership.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(DUE_SQL)
    for fn in (DUE_FN, FULL_FN):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    # Not for reports, so qrza_readonly gets nothing; qrza_app deletes nothing.
    op.execute("GRANT SELECT, INSERT ON qrza.recurring_expenses TO qrza_app")
    op.execute(f"GRANT UPDATE ({UPDATABLE}) ON qrza.recurring_expenses TO qrza_app")
    op.execute("GRANT SELECT, INSERT ON qrza.recurring_occurrences TO qrza_app")


def downgrade() -> None:
    _run(PREVIOUS_NOTIFICATIONS_INSERT)
    op.execute(f"DROP FUNCTION {DUE_FN}")
    op.execute("DROP TABLE qrza.recurring_occurrences")
    op.execute("DROP TABLE qrza.recurring_expenses")
    for fn in (*TRIGGER_FUNCTIONS, FULL_FN):
        op.execute(f"DROP FUNCTION {fn}")
