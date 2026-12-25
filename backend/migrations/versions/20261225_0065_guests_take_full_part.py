"""Guests take a full part in their group, in personal workspaces too.

Revision ID: 0065
Revises: 0057
Create Date: 2026-12-25

A guest is an external participant: in one group by invitation, no member of its
workspace. The policies already showed them their group's debts and settlements;
the API now serves those, and this fills in what the database still refused.

- Groups of a personal workspace take guests (docs/decisions.md, 2026-12-21, item
  13): ``guard_group_invitation_write`` and ``group_invitation_valid`` no longer
  ask for an organization workspace. A personal workspace still has no members
  but its Owner.
- A guest attaches receipts and payment proof. ``app.can_contribute()`` (an Owner,
  Admin or Member, or an active guest of some group of the workspace) decides who
  uploads and attaches; the attachment guards still check the group itself. A guest
  sees proof only of payments they made or got (it may show bank details), and of
  their own uploads only those since they joined.
- Someone who is no member sees debts and settlements only of groups they take
  part in. Being a party to one was enough before, so a former member who came
  back as a guest could have read their old ones in other groups.
- ``app.workspace_currency()`` gives a member or guest the currency of the
  workspace in context (a guest reads no workspace row).
- ``app.my_shared_groups()`` lists the groups the caller is a guest of, across
  workspaces, with who shared it, the workspace's name and terms and their own
  net there. It is how a guest finds their way back.
- A guest sees a personal workspace under its Owner's name, there and in the
  invitation's preview: every one is called "Personal".
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0065"
down_revision: str | Sequence[str] | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONTRIBUTE_FN = "app.can_contribute()"
DEFINER_FUNCTIONS = ("app.workspace_currency()", "app.my_shared_groups()", "app.guest_since()")

# 0046's guard; 0065 drops only its check of the workspace's type.
GROUP_GUARD_TEMPLATE = """CREATE OR REPLACE FUNCTION app.guard_group_invitation_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
{declare}BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.workspace_id IS DISTINCT FROM app.current_workspace()
           OR NOT app.is_group_manager(NEW.group_id) THEN
            RAISE EXCEPTION 'not allowed to invite to this group'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
{type_check}        IF NOT app.group_is_writable(NEW.group_id) THEN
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
    -- Anyone may record that a pending invitation's expiry has passed (the
    -- clean-up job does, as the system); nothing else changes.
    IF OLD.status = 'pending' AND NEW.status = 'expired' AND OLD.expires_at <= now()
       AND (NEW.responded_by, NEW.responded_at)
           IS NOT DISTINCT FROM (OLD.responded_by, OLD.responded_at) THEN
        RETURN NEW;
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
WORKSPACE_TYPE_DECLARE = """DECLARE
    ws_type text;
"""
WORKSPACE_TYPE_CHECK = """        SELECT w.type INTO ws_type FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
        IF ws_type IS DISTINCT FROM 'organization' THEN
            RAISE EXCEPTION 'personal_workspace_restricted: a personal workspace takes no one else'
                USING ERRCODE = 'check_violation';
        END IF;
"""

# 0016's function; 0065 drops only the workspace's type.
VALID_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.group_invitation_valid(inv uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.group_invitations i
        JOIN qrza.groups gr ON gr.id = i.group_id AND gr.workspace_id = i.workspace_id
        JOIN qrza.workspaces w ON w.id = i.workspace_id
        WHERE i.id = inv
          AND i.status = 'pending'
          AND i.expires_at > now()
          AND gr.status = 'active'
          AND w.status = 'active'{type_check}
          AND EXISTS (
              SELECT 1 FROM qrza.group_participants p
              JOIN qrza.workspace_members m ON m.workspace_id = p.workspace_id
               AND m.user_id = p.user_id AND m.status = 'active'
              WHERE p.group_id = i.group_id AND p.user_id = i.created_by
                AND p.status = 'active' AND p.participant_type = 'member'
                AND (m.role IN ('owner', 'admin')
                     OR (m.role = 'member' AND gr.created_by = i.created_by))
          )
    )
$$
"""
VALID_TYPE_CHECK = " AND w.type = 'organization'"

# 0019's function, with who may ask for it.
FILE_BYTES_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.workspace_file_bytes() RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce(sum(coalesce(f.actual_size_bytes, f.size_bytes)), 0)::bigint
    FROM qrza.files f
    WHERE f.workspace_id = app.current_workspace()
      AND {allowed}
      AND (f.status IN ('uploaded', 'ready')
           OR (f.status = 'pending' AND f.upload_expires_at > now()))
$$
"""
MEMBERS_UPLOAD = "app.member_role(app.current_workspace()) IN ('owner', 'admin', 'member')"

CONTRIBUTE_SQL = """
CREATE FUNCTION app.can_contribute() RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN app.member_role(app.current_workspace()) IS NULL
                THEN app.participates_in_workspace()
                ELSE app.member_role(app.current_workspace()) <> 'viewer' END
$$
"""

CAN_READ_FILE_SQL = """
CREATE OR REPLACE FUNCTION app.can_read_file(fid uuid, uploader uuid, ws uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT ws = app.current_workspace() AND (
        (uploader = app.current_user_id() AND app.member_role(ws) IS NOT NULL)
        OR EXISTS (SELECT 1 FROM qrza.expense_attachments a
                   WHERE a.file_id = fid AND a.workspace_id = ws AND a.detached_at IS NULL)
        OR EXISTS (SELECT 1 FROM qrza.settlement_attachments a
                   WHERE a.file_id = fid AND a.workspace_id = ws)
    )
$$
"""
PREVIOUS_CAN_READ_FILE_SQL = """
CREATE OR REPLACE FUNCTION app.can_read_file(fid uuid, uploader uuid, ws uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT ws = app.current_workspace() AND (
        (uploader = app.current_user_id() AND app.member_role(ws) IS NOT NULL)
        OR EXISTS (SELECT 1 FROM qrza.expense_attachments a
                   WHERE a.file_id = fid AND a.workspace_id = ws AND a.detached_at IS NULL)
        OR (app.member_role(ws) IS NOT NULL
            AND EXISTS (SELECT 1 FROM qrza.settlement_attachments a
                        WHERE a.file_id = fid AND a.workspace_id = ws))
    )
$$
"""

# 0016's function; 0065 names a personal workspace by its Owner: every one is called
# "Personal", which says nothing to the person invited.
PREVIEW_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.group_invitation_preview(p_token_hash bytea)
RETURNS TABLE (group_name text, workspace_name text, inviter_name text,
               expires_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT gr.name, {workspace_name}, u.display_name, i.expires_at
    FROM qrza.group_invitations i
    JOIN qrza.groups gr ON gr.id = i.group_id
    JOIN qrza.workspaces w ON w.id = i.workspace_id
    JOIN qrza.users u ON u.id = i.created_by
    WHERE octet_length(p_token_hash) = 32
      AND i.token_hash = p_token_hash
      AND app.group_invitation_valid(i.id)
$$
"""
OWNERS_NAME = """CASE WHEN w.type = 'personal'
                         THEN (SELECT o.display_name || '''s personal workspace'
                               FROM qrza.users o WHERE o.id = w.owner_user_id)
                         ELSE w.name END"""

DEFINER_SQL = """
CREATE FUNCTION app.workspace_currency() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT w.base_currency::text FROM qrza.workspaces w
    WHERE w.id = app.current_workspace()
      AND (app.member_role(w.id) IS NOT NULL OR app.participates_in_workspace())
$$;

-- Since when the caller has taken part in a group of the workspace in context.
CREATE FUNCTION app.guest_since() RETURNS timestamptz
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT min(p.joined_at) FROM qrza.group_participants p
    WHERE p.workspace_id = app.current_workspace()
      AND p.user_id = app.current_user_id()
      AND p.status = 'active'
$$;

-- Only the caller's own participations, by the user in context alone; a guest who
-- has since become a member finds the group in the workspace instead.
CREATE FUNCTION app.my_shared_groups()
RETURNS TABLE (workspace_id uuid, workspace_name text, workspace_status text, currency text,
               settlement_policy text, group_id uuid, group_name text, group_status text,
               shared_by text, joined_at timestamptz, net numeric)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT w.id,
           CASE WHEN w.type = 'personal' THEN o.display_name || '''s personal workspace'
                ELSE w.name END,
           w.status, w.base_currency::text, w.settlement_policy,
           g.id, g.name, g.status, inviter.display_name, p.joined_at,
           (SELECT coalesce(sum(CASE WHEN d.creditor_user_id = p.user_id
                                     THEN d.outstanding_amount
                                     ELSE -d.outstanding_amount END), 0)::numeric(18, 2)
            FROM qrza.debts d
            WHERE d.workspace_id = p.workspace_id AND d.group_id = p.group_id
              AND d.status IN ('open', 'partially_settled')
              AND p.user_id IN (d.debtor_user_id, d.creditor_user_id))
    FROM qrza.group_participants p
    JOIN qrza.groups g ON g.id = p.group_id AND g.workspace_id = p.workspace_id
    JOIN qrza.workspaces w ON w.id = p.workspace_id
    JOIN qrza.users o ON o.id = w.owner_user_id
    JOIN qrza.users inviter ON inviter.id = p.added_by
    WHERE p.user_id = app.current_user_id()
      AND p.status = 'active' AND p.participant_type = 'external'
      AND NOT EXISTS (
          SELECT 1 FROM qrza.workspace_members m
          WHERE m.workspace_id = p.workspace_id AND m.user_id = p.user_id
            AND m.status = 'active')
$$;
"""

# {member} is what being a party to a debt or settlement needs besides to see it,
# {here} to write to it, and {contributor} is who uploads and attaches. {own_upload}
# and {own_payment} are the files a guest reads: 0020's policies left them out.
POLICIES_TEMPLATE = """
DROP POLICY debts_select ON qrza.debts;
CREATE POLICY debts_select ON qrza.debts FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND (app.can_access_group(group_id)
             OR (app.current_user_id() IN (debtor_user_id, creditor_user_id){member}))
    );
DROP POLICY debts_update ON qrza.debts;
CREATE POLICY debts_update ON qrza.debts FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND (app.can_access_group(group_id)
             OR (app.current_user_id() IN (debtor_user_id, creditor_user_id){member}))
    );
DROP POLICY settlements_select ON qrza.settlements;
CREATE POLICY settlements_select ON qrza.settlements FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND ((app.current_user_id() IN (payer_user_id, recipient_user_id){member})
             OR app.can_access_group(group_id))
    );
DROP POLICY settlements_insert ON qrza.settlements;
CREATE POLICY settlements_insert ON qrza.settlements FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND recorded_by = app.current_user_id()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
        AND app.member_role(app.current_workspace()) IS DISTINCT FROM 'viewer'{here}
    );
DROP POLICY settlements_update ON qrza.settlements;
CREATE POLICY settlements_update ON qrza.settlements FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id){here}
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
        AND app.member_role(app.current_workspace()) IS DISTINCT FROM 'viewer'
    );

DROP POLICY files_select ON qrza.files;
CREATE POLICY files_select ON qrza.files FOR SELECT TO qrza_app
    USING (app.can_read_file(id, uploader_id, workspace_id){own_upload});
DROP POLICY settlement_attachments_select ON qrza.settlement_attachments;
CREATE POLICY settlement_attachments_select ON qrza.settlement_attachments
    FOR SELECT TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.settlements s
                    WHERE s.id = settlement_id{own_payment})
    );
DROP POLICY files_insert ON qrza.files;
CREATE POLICY files_insert ON qrza.files FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND uploader_id = app.current_user_id()
        AND {contributor}
        AND app.workspace_is_writable(workspace_id)
    );
DROP POLICY files_update ON qrza.files;
CREATE POLICY files_update ON qrza.files FOR UPDATE TO qrza_app
    USING (
        uploader_id = app.current_user_id()
        AND workspace_id = app.current_workspace()
        AND {contributor}
    )
    WITH CHECK (uploader_id = app.current_user_id() AND workspace_id = app.current_workspace());
DROP POLICY expense_attachments_insert ON qrza.expense_attachments;
CREATE POLICY expense_attachments_insert ON qrza.expense_attachments FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND attached_by = app.current_user_id()
        AND {contributor}
    );
DROP POLICY settlement_attachments_insert ON qrza.settlement_attachments;
CREATE POLICY settlement_attachments_insert ON qrza.settlement_attachments
    FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND attached_by = app.current_user_id()
        AND {contributor}
    );
"""
MEMBER = "\n                 AND app.member_role(app.current_workspace()) IS NOT NULL"
HERE = """
        AND (app.member_role(app.current_workspace()) IS NOT NULL
             OR app.is_group_participant(group_id))"""
OWN_UPLOAD = """
           OR (uploader_id = app.current_user_id()
               AND workspace_id = app.current_workspace()
               AND created_at >= app.guest_since())"""
OWN_PAYMENT = """
                      AND (app.member_role(app.current_workspace()) IS NOT NULL
                           OR app.current_user_id() IN (s.payer_user_id, s.recipient_user_id))"""
MEMBER_CONTRIBUTOR = "app.member_role(workspace_id) IN ('owner', 'admin', 'member')"


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _policies(
    *, member: str, here: str, contributor: str, own_upload: str, own_payment: str
) -> None:
    _run(
        POLICIES_TEMPLATE.replace("{member}", member)
        .replace("{here}", here)
        .replace("{contributor}", contributor)
        .replace("{own_upload}", own_upload)
        .replace("{own_payment}", own_payment)
    )


def _replace_policy_functions(
    *, valid_type_check: str, upload_allowed: str, workspace_name: str
) -> None:
    """Replace the three functions qrza_policy owns, as qrza_policy (which needs
    CREATE on the schema for it)."""
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute(VALID_TEMPLATE.replace("{type_check}", valid_type_check))
    op.execute(FILE_BYTES_TEMPLATE.replace("{allowed}", upload_allowed))
    op.execute(PREVIEW_TEMPLATE.replace("{workspace_name}", workspace_name))
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def upgrade() -> None:
    op.execute(GROUP_GUARD_TEMPLATE.replace("{declare}", "").replace("{type_check}", ""))

    op.execute(CONTRIBUTE_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {CONTRIBUTE_FN} FROM PUBLIC")
    # workspace_file_bytes calls it as qrza_policy.
    op.execute(f"GRANT EXECUTE ON FUNCTION {CONTRIBUTE_FN} TO qrza_app, qrza_policy")
    _replace_policy_functions(
        valid_type_check="", upload_allowed=CONTRIBUTE_FN, workspace_name=OWNERS_NAME
    )

    # Same pattern as 0014: grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(DEFINER_SQL)
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    op.execute(CAN_READ_FILE_SQL)
    _policies(
        member=MEMBER,
        here=HERE,
        contributor=CONTRIBUTE_FN,
        own_upload=OWN_UPLOAD,
        own_payment=OWN_PAYMENT,
    )


def downgrade() -> None:
    _policies(member="", here="", contributor=MEMBER_CONTRIBUTOR, own_upload="", own_payment="")
    op.execute(PREVIOUS_CAN_READ_FILE_SQL)
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"DROP FUNCTION {fn}")
    _replace_policy_functions(
        valid_type_check=VALID_TYPE_CHECK, upload_allowed=MEMBERS_UPLOAD, workspace_name="w.name"
    )
    op.execute(f"DROP FUNCTION {CONTRIBUTE_FN}")
    op.execute(
        GROUP_GUARD_TEMPLATE.replace("{declare}", WORKSPACE_TYPE_DECLARE).replace(
            "{type_check}", WORKSPACE_TYPE_CHECK
        )
    )
