"""Viewers settle their own debts, payments made together, and a word when added to a group.

Revision ID: 0067
Revises: 0066
Create Date: 2026-12-28

- A Viewer can owe or be owed money, so they record, confirm, reject and cancel the
  payments of their own debts (docs/decisions.md, 2026-12-28). ``settlements_insert``
  and ``settlements_update`` no longer refuse the role; both still ask that the caller
  is the payer or the recipient. ``app.can_contribute()`` still keeps Viewers from
  uploading, and 0041 from seeing payment accounts.
- Payments recorded or answered in one statement are one event for the other person.
  ``notify_settlement`` now runs once per statement and writes one notification per
  person and status, with the total and how many payments it covers (``data.count``).
  ``data.group_id`` is left out when they are in more than one group.
- ``notify_group_added`` tells a person that someone else added them to a group, or
  brought them back, in the ``invitation`` category that nothing used so far. The
  creator, a guest who accepts an invitation and an Owner who is handed a group left
  without a manager (0025) are not told.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0067"
down_revision: str | Sequence[str] | None = "0066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 0065's policies; {role} is what they ask of the caller's role.
POLICIES_TEMPLATE = """
DROP POLICY settlements_insert ON qrza.settlements;
CREATE POLICY settlements_insert ON qrza.settlements FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND recorded_by = app.current_user_id()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id){role}
        AND (app.member_role(app.current_workspace()) IS NOT NULL
             OR app.is_group_participant(group_id))
    );
DROP POLICY settlements_update ON qrza.settlements;
CREATE POLICY settlements_update ON qrza.settlements FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
        AND (app.member_role(app.current_workspace()) IS NOT NULL
             OR app.is_group_participant(group_id))
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id){role}
    );
"""
NOT_VIEWER = """
        AND app.member_role(app.current_workspace()) IS DISTINCT FROM 'viewer'"""

ENTITY_TEMPLATE = """
ALTER TABLE qrza.notifications DROP CONSTRAINT notifications_entity_type_check;
ALTER TABLE qrza.notifications ADD CONSTRAINT notifications_entity_type_check
    CHECK (entity_type IN ({types})){valid};
"""
ENTITY_TYPES = "'expense', 'settlement', 'ownership_transfer', 'workspace'"

# Both run as the caller, like 0017's: they read only what the actor can see.
# Every update that passes guard_settlement_write moves a pending payment, so the
# new rows are enough to say what happened.
SETTLEMENT_SQL = """
DROP TRIGGER notify_settlement ON qrza.settlements;

CREATE OR REPLACE FUNCTION app.notify_settlement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
    actor_name text;
    paid record;
    v_to uuid;
    v_category text;
    v_title text;
    v_body text;
    v_amount text;
BEGIN
    IF actor IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT left(u.display_name, 60) INTO actor_name FROM qrza.users u WHERE u.id = actor;
    actor_name := coalesce(actor_name, 'Someone');
    FOR paid IN
        SELECT s.workspace_id, s.payer_user_id, s.recipient_user_id, s.currency, s.status,
               sum(s.amount) AS total, count(*) AS payments, min(s.id::text)::uuid AS first_id,
               CASE WHEN count(DISTINCT s.group_id) = 1
                    THEN min(s.group_id::text) END AS group_id
        FROM changed s
        WHERE s.workspace_id = app.current_workspace()
        GROUP BY s.workspace_id, s.payer_user_id, s.recipient_user_id, s.currency, s.status
    LOOP
        v_to := paid.payer_user_id;
        v_category := 'settlement_confirmed';
        v_amount := format('%s %s', paid.currency, paid.total);
        IF paid.payments > 1 THEN
            v_amount := format('%s for %s bills', v_amount, paid.payments);
        END IF;
        IF TG_OP = 'INSERT' AND paid.status = 'pending' THEN
            v_to := paid.recipient_user_id;
            v_category := 'settlement_pending';
            v_title := 'Payment to confirm';
            v_body := format('%s says they paid you %s. Confirm or reject it.', actor_name,
                             v_amount);
        ELSIF TG_OP = 'INSERT' AND paid.status = 'completed' THEN
            v_title := 'Payment recorded';
            IF actor = paid.payer_user_id THEN
                v_to := paid.recipient_user_id;
                v_body := format('%s paid you %s', actor_name, v_amount);
            ELSE
                v_body := format('%s recorded your payment of %s', actor_name, v_amount);
            END IF;
        ELSIF TG_OP = 'UPDATE' AND paid.status = 'completed' THEN
            v_title := 'Payment confirmed';
            v_body := format('%s confirmed your payment of %s', actor_name, v_amount);
        ELSIF TG_OP = 'UPDATE' AND paid.status = 'rejected' THEN
            v_category := 'settlement_rejected';
            v_title := 'Payment rejected';
            v_body := format('%s rejected your payment of %s', actor_name, v_amount);
        ELSE
            CONTINUE;
        END IF;
        CONTINUE WHEN v_to = actor;
        INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body,
                                        entity_type, entity_id, data)
        VALUES (v_to, paid.workspace_id, v_category, v_title, v_body, 'settlement',
                paid.first_id,
                jsonb_strip_nulls(jsonb_build_object(
                    'group_id', paid.group_id, 'actor_name', actor_name,
                    'count', paid.payments)));
    END LOOP;
    RETURN NULL;
END $$;

CREATE TRIGGER notify_settlement_recorded AFTER INSERT ON qrza.settlements
    REFERENCING NEW TABLE AS changed
    FOR EACH STATEMENT EXECUTE FUNCTION app.notify_settlement();
CREATE TRIGGER notify_settlement_answered AFTER UPDATE ON qrza.settlements
    REFERENCING NEW TABLE AS changed
    FOR EACH STATEMENT EXECUTE FUNCTION app.notify_settlement();
"""

GROUP_ADDED_FN = "app.notify_group_added()"
GROUP_ADDED_SQL = """
CREATE FUNCTION app.notify_group_added() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
    actor_name text;
    v_group text;
BEGIN
    IF actor IS NULL OR actor = NEW.user_id
       OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR NEW.group_id::text = current_setting('qrza.handover_group', true) THEN
        RETURN NULL;
    END IF;
    SELECT left(u.display_name, 60) INTO actor_name FROM qrza.users u WHERE u.id = actor;
    actor_name := coalesce(actor_name, 'Someone');
    SELECT left(g.name, 60) INTO v_group FROM qrza.groups g WHERE g.id = NEW.group_id;
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body,
                                    entity_type, entity_id, data)
    VALUES (NEW.user_id, NEW.workspace_id, 'invitation', 'Added to a group',
            format('%s added you to %s', actor_name, coalesce(v_group, 'a group')),
            'group', NEW.group_id,
            jsonb_build_object('group_id', NEW.group_id, 'actor_name', actor_name));
    RETURN NULL;
END $$;

CREATE TRIGGER notify_group_added AFTER INSERT ON qrza.group_participants
    FOR EACH ROW WHEN (NEW.status = 'active')
    EXECUTE FUNCTION app.notify_group_added();
CREATE TRIGGER notify_group_added_back AFTER UPDATE OF status ON qrza.group_participants
    FOR EACH ROW WHEN (NEW.status = 'active' AND OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION app.notify_group_added();
"""

# 0017's function, one notification per payment.
PREVIOUS_SETTLEMENT_SQL = """
DROP TRIGGER notify_settlement_answered ON qrza.settlements;
DROP TRIGGER notify_settlement_recorded ON qrza.settlements;

CREATE OR REPLACE FUNCTION app.notify_settlement() RETURNS trigger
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

CREATE TRIGGER notify_settlement AFTER INSERT OR UPDATE ON qrza.settlements
    FOR EACH ROW EXECUTE FUNCTION app.notify_settlement();
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(POLICIES_TEMPLATE.replace("{role}", ""))
    _run(ENTITY_TEMPLATE.format(types=f"{ENTITY_TYPES}, 'group'", valid=""))
    _run(SETTLEMENT_SQL)
    _run(GROUP_ADDED_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {GROUP_ADDED_FN} FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP TRIGGER notify_group_added_back ON qrza.group_participants")
    op.execute("DROP TRIGGER notify_group_added ON qrza.group_participants")
    op.execute(f"DROP FUNCTION {GROUP_ADDED_FN}")
    _run(PREVIOUS_SETTLEMENT_SQL)
    # NOT VALID: notifications about groups written meanwhile stay.
    _run(ENTITY_TEMPLATE.format(types=ENTITY_TYPES, valid=" NOT VALID"))
    _run(POLICIES_TEMPLATE.replace("{role}", NOT_VIEWER))
