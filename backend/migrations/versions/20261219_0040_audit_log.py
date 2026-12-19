"""Append-only audit log, and the workspace switch for Owner/Admin oversight.

Revision ID: 0040
Revises: 0026
Create Date: 2026-12-19

``audit_events`` (DB design 6.6, SAD module 13) records who did what in a
workspace. Rows are written in the same transaction as the change they
describe, by AFTER triggers on the tables that change (never through the
outbox), so an action and its audit record can never be separated:

- members joining, leaving, being removed or rejoining, and role changes;
- workspace invitations and ownership transfers, and every change of state;
- workspace settings (name, policy, currency, oversight switch), archive, restore;
- groups (created, renamed, archived, restored), their participants and their
  invitations; a group left without a manager and handed to the Owner (0025) is
  ``participant.handed_over``, never an addition by whoever caused it;
- expenses (created, edited, reversed), settlements (recorded, confirmed,
  rejected, cancelled) and debt write-offs.

The triggers run as the caller and skip rows outside the current workspace (a
migration, or a workspace being created, has none yet). ``summary`` is a
human-readable line for timelines, written at the time; ``before`` and
``after`` hold only what changed, never secrets, tokens or full email
addresses (invitee emails are masked).

Nobody changes or deletes a row (no grant, and a trigger refuses it even for
the owner). qrza_app may insert directly only an ``oversight.read`` event, as
an Owner or Admin reading with oversight on (naming the group read and, for one
record in it, its type and id); everything else comes from the triggers. Owners and Admins read the workspace-wide events; a group's events
are read only by whoever can open the group (its participants, or an Owner or
Admin reading with oversight, which is itself audited and shown to every Owner
and Admin), so the log is never a way round the oversight switch.

``workspaces.oversight_enabled`` (off by default) is the Owner's switch for
oversight (API spec 3.2): ``app.can_access_group`` now honours ``app.oversight``
only while it is on, and only the Owner may change it.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0040"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUMMARY_MAX = 500

WORKSPACE_SQL = """
ALTER TABLE qrza.workspaces ADD COLUMN oversight_enabled boolean NOT NULL DEFAULT false;

-- Only the Owner turns oversight on or off.
CREATE FUNCTION app.guard_oversight_switch() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.oversight_enabled IS DISTINCT FROM OLD.oversight_enabled
       AND (NEW.id IS DISTINCT FROM app.current_workspace()
            OR NOT app.has_role(ARRAY['owner'])) THEN
        RAISE EXCEPTION 'only the Owner changes oversight'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER guard_oversight_switch BEFORE UPDATE OF oversight_enabled ON qrza.workspaces
    FOR EACH ROW EXECUTE FUNCTION app.guard_oversight_switch();

-- Runs as the caller: Owners and Admins read their own workspace's row, and a
-- policy helper running as qrza_policy reads it too. Anyone else gets false.
CREATE FUNCTION app.oversight_allowed() RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(
        (SELECT w.oversight_enabled FROM qrza.workspaces w
         WHERE w.id = app.current_workspace()),
        false)
$$;
"""

ACCESS_SQL = """
CREATE OR REPLACE FUNCTION app.can_access_group(g uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT app.is_group_participant(g)
        OR (app.oversight_on() AND app.has_role(ARRAY['owner', 'admin'])
            AND app.oversight_allowed())
$$;
"""

OLD_ACCESS_SQL = """
CREATE OR REPLACE FUNCTION app.can_access_group(g uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT app.is_group_participant(g)
        OR (app.oversight_on() AND app.has_role(ARRAY['owner', 'admin']))
$$;
"""

TABLE_SQL = f"""
CREATE TABLE qrza.audit_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- Insertion order: events of one transaction share created_at.
    seq bigint GENERATED ALWAYS AS IDENTITY,
    workspace_id uuid NOT NULL REFERENCES qrza.workspaces (id),
    group_id uuid,
    actor_user_id uuid REFERENCES qrza.users (id),
    actor_type text NOT NULL,
    action text NOT NULL,
    entity_type text NOT NULL,
    entity_id uuid,
    summary text NOT NULL,
    before jsonb,
    after jsonb,
    request_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_audit_events_group FOREIGN KEY (workspace_id, group_id)
        REFERENCES qrza.groups (workspace_id, id),
    CONSTRAINT ck_audit_events_actor_type CHECK (actor_type IN ('user', 'system')),
    CONSTRAINT ck_audit_events_actor CHECK ((actor_type = 'user') = (actor_user_id IS NOT NULL)),
    CONSTRAINT ck_audit_events_action CHECK (
        char_length(action) <= 64 AND action ~ '^[a-z_]+\\.[a-z_]+$'
    ),
    CONSTRAINT ck_audit_events_entity_type CHECK (
        char_length(entity_type) <= 40 AND entity_type ~ '^[a-z_]+$'
    ),
    CONSTRAINT ck_audit_events_summary CHECK (char_length(summary) BETWEEN 1 AND {SUMMARY_MAX}),
    CONSTRAINT ck_audit_events_request_id CHECK (char_length(request_id) <= 128)
);
CREATE INDEX ix_audit_events_workspace ON qrza.audit_events (workspace_id, created_at DESC, seq DESC);
CREATE INDEX ix_audit_events_group ON qrza.audit_events (group_id, created_at DESC, seq DESC)
    WHERE group_id IS NOT NULL;
CREATE INDEX ix_audit_events_entity ON qrza.audit_events (workspace_id, entity_type, entity_id);
CREATE INDEX ix_audit_events_actor
    ON qrza.audit_events (workspace_id, actor_user_id, created_at DESC);

CREATE TRIGGER forbid_change BEFORE DELETE OR UPDATE ON qrza.audit_events
    FOR EACH ROW EXECUTE FUNCTION app.forbid_change();
CREATE TRIGGER forbid_truncate BEFORE TRUNCATE ON qrza.audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION app.forbid_change();
"""

POLICIES_SQL = """
CREATE POLICY audit_events_select ON qrza.audit_events FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND CASE WHEN group_id IS NULL THEN app.has_role(ARRAY['owner', 'admin'])
                 ELSE app.can_access_group(group_id)
                      OR (action = 'oversight.read' AND app.has_role(ARRAY['owner', 'admin']))
            END
    );
-- The audit triggers write any event, as the caller; a direct insert is only an
-- Owner's or Admin's own oversight read, while oversight is on.
CREATE POLICY audit_events_insert ON qrza.audit_events FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND actor_user_id IS NOT DISTINCT FROM app.current_user_id()
        AND (pg_trigger_depth() > 0
             OR (action = 'oversight.read'
                 AND actor_user_id IS NOT NULL
                 AND app.oversight_on()
                 AND app.oversight_allowed()
                 AND app.has_role(ARRAY['owner', 'admin'])))
    );
"""

# Shared helpers, all running as the caller.
HELPERS_SQL = """
CREATE FUNCTION app.audit_write(
    ws uuid, grp uuid, act text, etype text, eid uuid, line text, old jsonb, new jsonb
) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    actor uuid := app.current_user_id();
BEGIN
    IF ws IS NULL OR ws IS DISTINCT FROM app.current_workspace() THEN
        RETURN;
    END IF;
    INSERT INTO qrza.audit_events (workspace_id, group_id, actor_user_id, actor_type, action,
                                   entity_type, entity_id, summary, before, after, request_id)
    VALUES (ws, grp, actor, CASE WHEN actor IS NULL THEN 'system' ELSE 'user' END, act, etype,
            eid, left(coalesce(nullif(line, ''), act), 500), nullif(old, '{}'::jsonb),
            nullif(new, '{}'::jsonb),
            left(nullif(current_setting('app.request_id', true), ''), 128));
END $$;

-- A display name the caller can see (their own, a co-member's or a
-- co-participant's in the group), else a neutral word.
CREATE FUNCTION app.audit_name(u uuid, g uuid DEFAULT NULL, fallback text DEFAULT 'someone')
RETURNS text
LANGUAGE plpgsql STABLE SET search_path = pg_catalog AS $$
DECLARE
    found text;
BEGIN
    IF u IS NULL THEN
        RETURN 'QRZA';
    END IF;
    SELECT left(x.display_name, 60) INTO found FROM qrza.users x WHERE x.id = u;
    IF found IS NULL AND g IS NOT NULL THEN
        SELECT left(p.display_name, 60) INTO found FROM app.group_profiles(g) p
        WHERE p.user_id = u;
    END IF;
    IF found IS NULL THEN
        -- Someone who just left or was removed: remembered by audit_remember_name
        -- while the caller could still see them, earlier in this transaction.
        found := nullif(current_setting('app.audit_name_' || replace(u::text, '-', ''), true), '');
    END IF;
    RETURN coalesce(found, fallback);
END $$;

-- BEFORE a member or participant stops being active, remember their name for the
-- AFTER trigger's summary (the caller may no longer see them once the row changes).
CREATE FUNCTION app.audit_remember_name() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    found text;
BEGIN
    IF OLD.status = 'active' AND NEW.status IS DISTINCT FROM OLD.status THEN
        found := app.audit_name(OLD.user_id, (to_jsonb(OLD) ->> 'group_id')::uuid, '');
        IF found <> '' THEN
            PERFORM set_config('app.audit_name_' || replace(OLD.user_id::text, '-', ''), found,
                               true);
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION app.audit_actor(g uuid DEFAULT NULL) RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT app.audit_name(app.current_user_id(), g, 'Someone')
$$;

CREATE FUNCTION app.audit_money(amount numeric, currency text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT currency || ' ' || to_char(abs(amount), 'FM999,999,999,999,990.00')
$$;

-- a***@example.com: enough to tell invitations apart, not the address.
CREATE FUNCTION app.audit_mask_email(email text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN email IS NULL THEN NULL
                WHEN position('@' IN email) < 2 THEN '***'
                ELSE left(email, 1) || '***' || substr(email, position('@' IN email)) END
$$;

-- The keys of a whose value differs in b.
CREATE FUNCTION app.audit_changed(a jsonb, b jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(jsonb_object_agg(k, a -> k), '{}'::jsonb)
    FROM jsonb_object_keys(a) k WHERE (a -> k) IS DISTINCT FROM (b -> k)
$$;
"""

TRIGGERS_SQL = """
CREATE FUNCTION app.audit_workspace() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    who text := app.audit_actor();
    old_v jsonb;
    new_v jsonb;
    what text;
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM app.audit_write(NEW.id, NULL,
            CASE NEW.status WHEN 'archived' THEN 'workspace.archived' ELSE 'workspace.restored' END,
            'workspace', NEW.id,
            format('%s %s the workspace', who,
                   CASE NEW.status WHEN 'archived' THEN 'archived' ELSE 'restored' END),
            jsonb_build_object('status', OLD.status), jsonb_build_object('status', NEW.status));
    END IF;
    IF NEW.oversight_enabled IS DISTINCT FROM OLD.oversight_enabled THEN
        PERFORM app.audit_write(NEW.id, NULL, 'workspace.oversight_changed', 'workspace', NEW.id,
            format('%s turned oversight %s', who,
                   CASE WHEN NEW.oversight_enabled THEN 'on' ELSE 'off' END),
            jsonb_build_object('oversight_enabled', OLD.oversight_enabled),
            jsonb_build_object('oversight_enabled', NEW.oversight_enabled));
    END IF;
    old_v := jsonb_build_object('name', OLD.name, 'description', OLD.description,
                                'base_currency', OLD.base_currency,
                                'settlement_policy', OLD.settlement_policy);
    new_v := jsonb_build_object('name', NEW.name, 'description', NEW.description,
                                'base_currency', NEW.base_currency,
                                'settlement_policy', NEW.settlement_policy);
    IF old_v IS DISTINCT FROM new_v THEN
        SELECT string_agg(replace(k, '_', ' '), ', ' ORDER BY k) INTO what
        FROM jsonb_object_keys(app.audit_changed(new_v, old_v)) k;
        PERFORM app.audit_write(NEW.id, NULL, 'workspace.updated', 'workspace', NEW.id,
            format('%s changed the workspace %s', who, what),
            app.audit_changed(old_v, new_v), app.audit_changed(new_v, old_v));
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_member() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    me uuid := app.current_user_id();
    who text := app.audit_actor();
    them text := app.audit_name(NEW.user_id);
    act text;
    line text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF me IS NOT DISTINCT FROM NEW.user_id THEN
            line := format('%s joined the workspace as %s', who, NEW.role);
        ELSE
            line := format('%s added %s as %s', who, them, NEW.role);
        END IF;
        PERFORM app.audit_write(NEW.workspace_id, NULL, 'member.joined', 'member', NEW.user_id,
            line, NULL,
            jsonb_build_object('role', NEW.role, 'joined_via', NEW.joined_via));
        RETURN NULL;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = 'active' THEN
            act := 'member.rejoined';
            line := CASE WHEN me IS NOT DISTINCT FROM NEW.user_id
                         THEN format('%s rejoined the workspace as %s', who, NEW.role)
                         ELSE format('%s added %s back as %s', who, them, NEW.role) END;
        ELSIF NEW.status = 'left' THEN
            act := 'member.left';
            line := format('%s left the workspace', them);
        ELSE
            act := 'member.removed';
            line := format('%s removed %s from the workspace', who, them);
        END IF;
        PERFORM app.audit_write(NEW.workspace_id, NULL, act, 'member', NEW.user_id, line,
            jsonb_build_object('status', OLD.status, 'role', OLD.role),
            jsonb_build_object('status', NEW.status, 'role', NEW.role));
    ELSIF NEW.role IS DISTINCT FROM OLD.role THEN
        PERFORM app.audit_write(NEW.workspace_id, NULL, 'member.role_changed', 'member',
            NEW.user_id,
            CASE WHEN NEW.role = 'owner'
                 THEN format('%s became the owner of the workspace', them)
                 WHEN OLD.role = 'owner'
                 THEN format('%s handed over ownership and is now %s', them, NEW.role)
                 ELSE format('%s changed %s''s role from %s to %s', who, them, OLD.role,
                             NEW.role) END,
            jsonb_build_object('role', OLD.role), jsonb_build_object('role', NEW.role));
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_invitation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    who text := app.audit_actor();
    target text;
BEGIN
    target := CASE WHEN NEW.kind = 'email' THEN app.audit_mask_email(NEW.email::text)
                   ELSE 'an invitation link' END;
    IF TG_OP = 'INSERT' THEN
        PERFORM app.audit_write(NEW.workspace_id, NULL, 'invitation.created', 'invitation',
            NEW.id,
            CASE WHEN NEW.kind = 'email'
                 THEN format('%s invited %s as %s', who, target, NEW.role)
                 ELSE format('%s created an invitation link for the %s role', who, NEW.role) END,
            NULL,
            jsonb_build_object('kind', NEW.kind, 'role', NEW.role, 'max_uses', NEW.max_uses,
                               'email', app.audit_mask_email(NEW.email::text),
                               'expires_at', NEW.expires_at));
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM app.audit_write(NEW.workspace_id, NULL, 'invitation.' || NEW.status,
            'invitation', NEW.id,
            CASE NEW.status
                WHEN 'accepted' THEN format('%s accepted the invitation for %s', who, target)
                WHEN 'rejected' THEN format('%s declined the invitation for %s', who, target)
                WHEN 'revoked' THEN format('%s revoked the invitation for %s', who, target)
                WHEN 'exhausted' THEN 'An invitation link reached its limit of uses'
                ELSE format('The invitation for %s expired', target) END,
            jsonb_build_object('status', OLD.status), jsonb_build_object('status', NEW.status));
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_ownership_transfer() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    who text := app.audit_actor();
    act text;
    line text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        act := 'ownership_transfer.offered';
        line := format('%s offered ownership of the workspace to %s', who,
                       app.audit_name(NEW.to_user_id));
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        act := 'ownership_transfer.' || NEW.status;
        line := CASE NEW.status
            WHEN 'accepted' THEN format('%s accepted ownership of the workspace', who)
            WHEN 'declined' THEN format('%s declined ownership of the workspace', who)
            WHEN 'cancelled' THEN format('%s cancelled the ownership transfer', who)
            ELSE 'An ownership transfer expired' END;
    ELSE
        RETURN NULL;
    END IF;
    PERFORM app.audit_write(NEW.workspace_id, NULL, act, 'ownership_transfer', NEW.id, line,
        CASE WHEN TG_OP = 'UPDATE' THEN jsonb_build_object('status', OLD.status) END,
        jsonb_build_object('status', NEW.status, 'from_user_id', NEW.from_user_id,
                           'to_user_id', NEW.to_user_id));
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_group() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    who text := app.audit_actor(NEW.id);
    old_v jsonb;
    new_v jsonb;
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM app.audit_write(NEW.workspace_id, NEW.id, 'group.created', 'group', NEW.id,
            format('%s created the group "%s"', who, left(NEW.name, 80)), NULL,
            jsonb_build_object('name', NEW.name));
        RETURN NULL;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM app.audit_write(NEW.workspace_id, NEW.id,
            CASE NEW.status WHEN 'archived' THEN 'group.archived' ELSE 'group.restored' END,
            'group', NEW.id,
            format('%s %s the group', who,
                   CASE NEW.status WHEN 'archived' THEN 'archived' ELSE 'restored' END),
            jsonb_build_object('status', OLD.status), jsonb_build_object('status', NEW.status));
    END IF;
    old_v := jsonb_build_object('name', OLD.name, 'description', OLD.description);
    new_v := jsonb_build_object('name', NEW.name, 'description', NEW.description);
    IF old_v IS DISTINCT FROM new_v THEN
        PERFORM app.audit_write(NEW.workspace_id, NEW.id, 'group.updated', 'group', NEW.id,
            CASE WHEN NEW.name IS DISTINCT FROM OLD.name
                 THEN format('%s renamed the group from "%s" to "%s"', who, left(OLD.name, 80),
                             left(NEW.name, 80))
                 ELSE format('%s changed the group description', who) END,
            app.audit_changed(old_v, new_v), app.audit_changed(new_v, old_v));
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_participant() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    me uuid := app.current_user_id();
    who text := app.audit_actor(NEW.group_id);
    them text := app.audit_name(NEW.user_id, NEW.group_id);
    act text;
    line text;
BEGIN
    -- A group left without a manager handed to the workspace Owner (0025): a new
    -- 'handover' participation, or an earlier one made active again from inside
    -- hand_over_unmanaged_groups (deeper than a trigger on a client's statement)
    -- while it marks this group. Not an addition by whoever caused it.
    IF NEW.status = 'active' AND NEW.participant_type = 'member'
       AND ((TG_OP = 'INSERT' AND NEW.joined_via = 'handover')
            OR (TG_OP = 'UPDATE' AND OLD.status IS DISTINCT FROM 'active'
                AND pg_trigger_depth() > 1
                AND current_setting('qrza.handover_group', true) = NEW.group_id::text)) THEN
        PERFORM app.audit_write(NEW.workspace_id, NEW.group_id, 'participant.handed_over',
            'participant', NEW.user_id,
            'The group had no manager left, so it was handed to '
                || coalesce(nullif(app.audit_name(NEW.user_id, NEW.group_id, '') || ', ', ', '),
                            '') || 'the workspace Owner',
            CASE WHEN TG_OP = 'UPDATE' THEN jsonb_build_object('status', OLD.status) END,
            jsonb_build_object('status', NEW.status, 'participant_type', NEW.participant_type,
                               'reason', 'no_manager_left'));
        RETURN NULL;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.joined_via = 'creator' THEN
            RETURN NULL;  -- part of group.created
        END IF;
        act := 'participant.added';
        line := CASE WHEN me IS NOT DISTINCT FROM NEW.user_id
                     THEN format('%s joined the group', who)
                     ELSE format('%s added %s to the group', who, them) END;
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = 'active' THEN
            act := 'participant.rejoined';
            line := CASE WHEN me IS NOT DISTINCT FROM NEW.user_id
                         THEN format('%s rejoined the group', who)
                         ELSE format('%s added %s back to the group', who, them) END;
        ELSIF NEW.status = 'left' THEN
            act := 'participant.left';
            line := format('%s left the group', them);
        ELSE
            act := 'participant.removed';
            line := format('%s removed %s from the group', who, them);
        END IF;
    ELSE
        RETURN NULL;
    END IF;
    PERFORM app.audit_write(NEW.workspace_id, NEW.group_id, act, 'participant', NEW.user_id,
        line,
        CASE WHEN TG_OP = 'UPDATE' THEN jsonb_build_object('status', OLD.status) END,
        jsonb_build_object('status', NEW.status, 'participant_type', NEW.participant_type));
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_group_invitation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    who text := app.audit_actor(NEW.group_id);
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM app.audit_write(NEW.workspace_id, NEW.group_id, 'group_invitation.created',
            'group_invitation', NEW.id,
            format('%s invited someone from outside the workspace to the group', who), NULL,
            jsonb_build_object('email', app.audit_mask_email(NEW.invitee_email::text),
                               'invitee_user_id', NEW.invitee_user_id,
                               'expires_at', NEW.expires_at));
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM app.audit_write(NEW.workspace_id, NEW.group_id,
            'group_invitation.' || NEW.status, 'group_invitation', NEW.id,
            CASE NEW.status
                WHEN 'accepted' THEN format('%s accepted an invitation to the group', who)
                WHEN 'rejected' THEN format('%s declined an invitation to the group', who)
                WHEN 'revoked' THEN format('%s revoked an invitation to the group', who)
                ELSE 'An invitation to the group expired' END,
            jsonb_build_object('status', OLD.status), jsonb_build_object('status', NEW.status));
    END IF;
    RETURN NULL;
END $$;

-- Each revision of an expense: created, edited (or corrected), reversed.
CREATE FUNCTION app.audit_expense_revision() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    v_group uuid;
    who text;
    prev record;
    what text := format('"%s"', left(NEW.title, 80));
BEGIN
    SELECT e.group_id INTO v_group FROM qrza.expenses e WHERE e.id = NEW.expense_id;
    who := app.audit_actor(v_group);
    IF NEW.kind = 'original' THEN
        PERFORM app.audit_write(NEW.workspace_id, v_group, 'expense.created', 'expense',
            NEW.expense_id,
            format('%s added %s (%s)', who, what, app.audit_money(NEW.amount, NEW.currency)),
            NULL,
            jsonb_build_object('title', NEW.title, 'amount', NEW.amount::text,
                               'currency', NEW.currency, 'expense_date', NEW.expense_date,
                               'split_method', NEW.split_method));
        RETURN NULL;
    END IF;
    SELECT r.title, r.amount, r.expense_date, r.split_method INTO prev
    FROM qrza.expense_revisions r
    WHERE r.expense_id = NEW.expense_id AND r.revision_no = NEW.revision_no - 1;
    IF NEW.kind = 'reversal' THEN
        PERFORM app.audit_write(NEW.workspace_id, v_group, 'expense.reversed', 'expense',
            NEW.expense_id, format('%s reversed %s', who, what),
            jsonb_build_object('amount', prev.amount::text),
            jsonb_build_object('amount', NEW.amount::text, 'reason', NEW.reason));
        RETURN NULL;
    END IF;
    PERFORM app.audit_write(NEW.workspace_id, v_group, 'expense.edited', 'expense',
        NEW.expense_id,
        CASE WHEN prev.amount IS DISTINCT FROM NEW.amount
             THEN format('%s edited %s: %s to %s', who, what,
                         app.audit_money(prev.amount, NEW.currency),
                         app.audit_money(NEW.amount, NEW.currency))
             ELSE format('%s edited %s', who, what) END,
        jsonb_build_object('title', prev.title, 'amount', prev.amount::text,
                           'expense_date', prev.expense_date,
                           'split_method', prev.split_method),
        jsonb_build_object('title', NEW.title, 'amount', NEW.amount::text,
                           'expense_date', NEW.expense_date, 'split_method', NEW.split_method,
                           'kind', NEW.kind, 'reason', NEW.reason));
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_settlement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    who text := app.audit_actor(NEW.group_id);
    money text := app.audit_money(NEW.amount, NEW.currency);
    parties text;
    act text;
    line text;
BEGIN
    parties := format('%s from %s to %s', money,
                      app.audit_name(NEW.payer_user_id, NEW.group_id),
                      app.audit_name(NEW.recipient_user_id, NEW.group_id));
    IF TG_OP = 'INSERT' THEN
        act := 'settlement.recorded';
        line := format('%s recorded a payment of %s%s', who, parties,
                       CASE WHEN NEW.status = 'pending' THEN ', waiting for confirmation'
                            ELSE '' END);
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        act := CASE NEW.status WHEN 'completed' THEN 'settlement.confirmed'
                               ELSE 'settlement.' || NEW.status END;
        line := format('%s %s the payment of %s', who,
                       CASE NEW.status WHEN 'completed' THEN 'confirmed'
                                       WHEN 'rejected' THEN 'rejected'
                                       ELSE 'cancelled' END,
                       parties);
    ELSE
        RETURN NULL;
    END IF;
    PERFORM app.audit_write(NEW.workspace_id, NEW.group_id, act, 'settlement', NEW.id, line,
        CASE WHEN TG_OP = 'UPDATE' THEN jsonb_build_object('status', OLD.status) END,
        jsonb_build_object('status', NEW.status, 'amount', NEW.amount::text,
                           'currency', NEW.currency, 'method', NEW.method,
                           'debt_id', NEW.debt_id, 'payer_user_id', NEW.payer_user_id,
                           'recipient_user_id', NEW.recipient_user_id));
    RETURN NULL;
END $$;

CREATE FUNCTION app.audit_write_off() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    debt record;
BEGIN
    SELECT d.group_id, d.debtor_user_id, d.creditor_user_id, d.currency INTO debt
    FROM qrza.debts d WHERE d.id = NEW.debt_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    PERFORM app.audit_write(NEW.workspace_id, debt.group_id, 'debt.written_off', 'debt',
        NEW.debt_id,
        format('%s wrote off %s owed by %s', app.audit_actor(debt.group_id),
               app.audit_money(NEW.amount, debt.currency),
               app.audit_name(debt.debtor_user_id, debt.group_id)),
        NULL,
        jsonb_build_object('amount', abs(NEW.amount)::text, 'currency', debt.currency,
                           'outstanding_after', NEW.outstanding_after::text,
                           'debtor_user_id', debt.debtor_user_id,
                           'creditor_user_id', debt.creditor_user_id));
    RETURN NULL;
END $$;

CREATE TRIGGER audit_workspace AFTER UPDATE ON qrza.workspaces
    FOR EACH ROW EXECUTE FUNCTION app.audit_workspace();
CREATE TRIGGER audit_remember_name BEFORE UPDATE OF status ON qrza.workspace_members
    FOR EACH ROW EXECUTE FUNCTION app.audit_remember_name();
CREATE TRIGGER audit_remember_name BEFORE UPDATE OF status ON qrza.group_participants
    FOR EACH ROW EXECUTE FUNCTION app.audit_remember_name();
CREATE TRIGGER audit_member AFTER INSERT OR UPDATE ON qrza.workspace_members
    FOR EACH ROW EXECUTE FUNCTION app.audit_member();
CREATE TRIGGER audit_invitation AFTER INSERT OR UPDATE OF status ON qrza.workspace_invitations
    FOR EACH ROW EXECUTE FUNCTION app.audit_invitation();
CREATE TRIGGER audit_ownership_transfer AFTER INSERT OR UPDATE OF status
    ON qrza.ownership_transfers
    FOR EACH ROW EXECUTE FUNCTION app.audit_ownership_transfer();
CREATE TRIGGER audit_group AFTER INSERT OR UPDATE ON qrza.groups
    FOR EACH ROW EXECUTE FUNCTION app.audit_group();
CREATE TRIGGER audit_participant AFTER INSERT OR UPDATE OF status ON qrza.group_participants
    FOR EACH ROW EXECUTE FUNCTION app.audit_participant();
CREATE TRIGGER audit_group_invitation AFTER INSERT OR UPDATE OF status
    ON qrza.group_invitations
    FOR EACH ROW EXECUTE FUNCTION app.audit_group_invitation();
CREATE TRIGGER audit_expense_revision AFTER INSERT ON qrza.expense_revisions
    FOR EACH ROW EXECUTE FUNCTION app.audit_expense_revision();
CREATE TRIGGER audit_settlement AFTER INSERT OR UPDATE OF status ON qrza.settlements
    FOR EACH ROW EXECUTE FUNCTION app.audit_settlement();
CREATE TRIGGER audit_write_off AFTER INSERT ON qrza.debt_ledger_entries
    FOR EACH ROW WHEN (NEW.entry_type = 'write_off')
    EXECUTE FUNCTION app.audit_write_off();
"""

TRIGGERS = {
    "audit_workspace": "workspaces",
    "audit_member": "workspace_members",
    "audit_invitation": "workspace_invitations",
    "audit_ownership_transfer": "ownership_transfers",
    "audit_group": "groups",
    "audit_participant": "group_participants",
    "audit_group_invitation": "group_invitations",
    "audit_expense_revision": "expense_revisions",
    "audit_settlement": "settlements",
    "audit_write_off": "debt_ledger_entries",
}

TRIGGER_FUNCTIONS = (
    "app.guard_oversight_switch()",
    *(f"app.{name}()" for name in TRIGGERS),
    "app.audit_remember_name()",
)
HELPER_FUNCTIONS = (
    "app.oversight_allowed()",
    "app.audit_write(uuid, uuid, text, text, uuid, text, jsonb, jsonb)",
    "app.audit_name(uuid, uuid, text)",
    "app.audit_actor(uuid)",
    "app.audit_money(numeric, text)",
    "app.audit_mask_email(text)",
    "app.audit_changed(jsonb, jsonb)",
)


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(WORKSPACE_SQL)
    _run(TABLE_SQL)
    op.execute("ALTER TABLE qrza.audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE qrza.audit_events FORCE ROW LEVEL SECURITY")
    _run(HELPERS_SQL)
    for fn in HELPER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
    # can_access_group runs as qrza_policy inside app.group_profiles, and as the
    # reporting role in its policies.
    op.execute("GRANT EXECUTE ON FUNCTION app.oversight_allowed() TO qrza_policy, qrza_readonly")
    _run(ACCESS_SQL)
    _run(POLICIES_SQL)
    _run(TRIGGERS_SQL)
    for fn in TRIGGER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    # Read and append only; reports read nothing here.
    op.execute("GRANT SELECT, INSERT ON qrza.audit_events TO qrza_app")


def downgrade() -> None:
    for table in ("workspace_members", "group_participants"):
        op.execute(f"DROP TRIGGER audit_remember_name ON qrza.{table}")
    for name, table in TRIGGERS.items():
        op.execute(f"DROP TRIGGER {name} ON qrza.{table}")
    for fn in TRIGGER_FUNCTIONS[1:]:
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP TABLE qrza.audit_events")
    _run(OLD_ACCESS_SQL)
    for fn in HELPER_FUNCTIONS[1:]:
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP TRIGGER guard_oversight_switch ON qrza.workspaces")
    op.execute(f"DROP FUNCTION {TRIGGER_FUNCTIONS[0]}")
    op.execute("DROP FUNCTION app.oversight_allowed()")
    op.execute("ALTER TABLE qrza.workspaces DROP COLUMN oversight_enabled")
