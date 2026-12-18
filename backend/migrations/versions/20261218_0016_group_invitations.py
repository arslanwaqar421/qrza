"""Group invitations: a group manager invites an outside person to one group.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-18

An external participant joins one group by invitation and belongs to no
workspace. The policies from 0004 and 0005 already confine them to the groups
they take part in (``app.is_group_participant`` counts an active external
participant, ``app.member_role`` is NULL for them). This adds the way in.

Managers of a group (``app.is_group_manager``) create, list and revoke its
invitations. ``guard_group_invitation_write`` (runs as the caller) refuses
invitations to a personal workspace, an archived group or workspace, and, when
the caller is an Owner or Admin, to the email of an active member of the
workspace (a Member who manages a group as its creator is not told whose email
that is: the invitation is made, and accepting it refuses members), and owns
created_by, created_at,
status, responded_* and the expiry: 7 days from now(), whatever was sent. A
manager may only revoke a pending invitation, or mark one past its expiry as
expired. One pending invitation per email and group
(``uq_group_invitations_pending``).

Accepting (or rejecting) runs in one transaction, as the invitee:

1. ``app.group_invitation_for_token`` (read-only, SECURITY DEFINER) takes a
   transaction-level advisory lock on the token hash and returns only the
   invitation's id and workspace.
2. The app sets the workspace in context and the presented hash in
   ``app.group_invitation_token_hash``. ``group_invitations_invitee_*`` then
   show and let the invitee update that one invitation, and only while
   ``app.group_invitation_acceptable`` holds: it is pending, unexpired, in an
   active group of an active organization workspace, its issuer still manages
   the group, and it is addressed to the caller's own, verified email; and the
   caller was not removed from the group after it was made.
3. The guard stamps responded_by and responded_at (now()) and allows only
   'accepted' (never by an active member of the workspace) or 'rejected'.
4. The invitee inserts their own participation as participant_type 'external',
   joined_via 'invitation', added_by the inviter, or reactivates an earlier
   participation of theirs: an external one as it was, or one that ended with
   their workspace membership, which becomes external (they are no member now).
   ``participants_insert`` and ``guard_participant_write`` allow that only with
   ``app.group_invitation_accepted_now``: this transaction recorded the caller's
   acceptance of the presented invitation to that group (responded_at = now(),
   which only this transaction can match).

Also:

- ``app.group_invitation_preview`` (read-only, SECURITY DEFINER) answers, for a
  token alone, the group's and workspace's names and the inviter's display
  name while the invitation can still be accepted; nothing else.
- ``app.group_roster`` gives a visible group's active participants with their
  name and derived role, so an external participant, who reads no
  workspace_members row, sees the same list as members do.
- ``app.workspace_member_email`` answers, only to Owners and Admins of the
  current workspace and only from a trigger (the invitation guard), whether an
  email belongs to one of its active members.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0016"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRESENTED_FN = "app.presented_group_invitation_hash()"
VALID_FN = "app.group_invitation_valid(uuid)"
GUARD_FN = "app.guard_group_invitation_write()"

SCHEMA_SQL = """
ALTER TABLE qrza.group_invitations ADD COLUMN responded_by uuid REFERENCES qrza.users (id);
CREATE UNIQUE INDEX uq_group_invitations_pending
    ON qrza.group_invitations (group_id, invitee_email) WHERE status = 'pending';
"""

PRESENTED_SQL = """
-- The hash of the group invitation token the caller presented, for this
-- transaction only.
CREATE FUNCTION app.presented_group_invitation_hash() RETURNS bytea
LANGUAGE sql STABLE PARALLEL SAFE SET search_path = pg_catalog AS $$
    SELECT decode(nullif(current_setting('app.group_invitation_token_hash', true), ''), 'hex')
$$;
"""

# Not a definer and granted to nobody: only the definer functions below call it,
# and they run as qrza_policy, its owner.
VALID_SQL = """
-- The invitation can still be taken up: pending and unexpired, in an active group
-- of an active organization workspace, and its issuer still manages the group.
CREATE FUNCTION app.group_invitation_valid(inv uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.group_invitations i
        JOIN qrza.groups gr ON gr.id = i.group_id AND gr.workspace_id = i.workspace_id
        JOIN qrza.workspaces w ON w.id = i.workspace_id
        WHERE i.id = inv
          AND i.status = 'pending'
          AND i.expires_at > now()
          AND gr.status = 'active'
          AND w.status = 'active' AND w.type = 'organization'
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
$$;
"""

DEFINER_SQL = """
-- Accepting step 1: the invitation a token belongs to, and nothing else about it.
-- The lock serialises every answer to one token until its transaction ends.
CREATE FUNCTION app.group_invitation_for_token(p_token_hash bytea)
RETURNS TABLE (id uuid, workspace_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
#variable_conflict use_column
BEGIN
    IF app.current_user_id() IS NULL OR octet_length(p_token_hash) IS DISTINCT FROM 32 THEN
        RETURN;
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'answering an invitation needs read committed isolation'
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    PERFORM pg_advisory_xact_lock(
        hashtextextended('group-invitation:' || encode(p_token_hash, 'hex'), 0)
    );
    RETURN QUERY
        SELECT i.id, i.workspace_id FROM qrza.group_invitations i
        WHERE i.token_hash = p_token_hash;
END $$;

-- What the holder of a token may see before signing in: the names of the group,
-- its workspace and the inviter, while the invitation can still be taken up.
CREATE FUNCTION app.group_invitation_preview(p_token_hash bytea)
RETURNS TABLE (group_name text, workspace_name text, inviter_name text,
               expires_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT gr.name, w.name, u.display_name, i.expires_at
    FROM qrza.group_invitations i
    JOIN qrza.groups gr ON gr.id = i.group_id
    JOIN qrza.workspaces w ON w.id = i.workspace_id
    JOIN qrza.users u ON u.id = i.created_by
    WHERE octet_length(p_token_hash) = 32
      AND i.token_hash = p_token_hash
      AND app.group_invitation_valid(i.id)
$$;

-- The presented invitation, in the current workspace, can still be taken up by
-- the caller: someone removed from the group comes back only through an
-- invitation made after.
CREATE FUNCTION app.group_invitation_open(inv uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.current_user_id() IS NOT NULL AND EXISTS (
        SELECT 1 FROM qrza.group_invitations i
        WHERE i.id = inv
          AND i.workspace_id = app.current_workspace()
          AND i.token_hash = app.presented_group_invitation_hash()
          AND app.group_invitation_valid(i.id)
          AND NOT EXISTS (
              SELECT 1 FROM qrza.group_participants r
              WHERE r.group_id = i.group_id AND r.user_id = app.current_user_id()
                AND r.status = 'removed' AND r.removed_at >= i.created_at
          )
    )
$$;

-- ...and the caller may answer it: it is addressed to their own, verified email.
CREATE FUNCTION app.group_invitation_acceptable(inv uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.group_invitation_open(inv) AND EXISTS (
        SELECT 1 FROM qrza.group_invitations i
        JOIN qrza.users u ON u.id = app.current_user_id()
        WHERE i.id = inv
          AND u.status = 'active'
          AND u.email_verified_at IS NOT NULL
          AND u.email OPERATOR(public.=) i.invitee_email
    )
$$;

-- This transaction recorded the caller's acceptance of the presented invitation
-- to group g (from p_inviter, when given), and the caller is no member of the
-- current workspace.
CREATE FUNCTION app.group_invitation_accepted_now(g uuid, p_inviter uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.member_role(app.current_workspace()) IS NULL AND EXISTS (
        SELECT 1 FROM qrza.group_invitations i
        WHERE i.group_id = g
          AND i.workspace_id = app.current_workspace()
          AND i.token_hash = app.presented_group_invitation_hash()
          AND i.status = 'accepted'
          AND i.responded_by = app.current_user_id()
          AND i.responded_at = now()
          AND (p_inviter IS NULL OR i.created_by = p_inviter)
          AND NOT EXISTS (
              SELECT 1 FROM qrza.group_participants r
              WHERE r.group_id = i.group_id AND r.user_id = app.current_user_id()
                AND r.status = 'removed' AND r.removed_at >= i.created_at
          )
    )
$$;

-- For Owners and Admins of the current workspace, from a trigger only (the
-- invitation guard): the email belongs to one of its active members (who join a
-- group directly, never by invitation). Anyone else learns nothing: false.
CREATE FUNCTION app.workspace_member_email(p_email public.citext) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT pg_trigger_depth() > 0
       AND coalesce(app.member_role(app.current_workspace()) IN ('owner', 'admin'), false)
       AND EXISTS (
        SELECT 1 FROM qrza.workspace_members m
        JOIN qrza.users u ON u.id = m.user_id
        WHERE m.workspace_id = app.current_workspace() AND m.status = 'active'
          AND u.email OPERATOR(public.=) p_email
    )
$$;

-- A visible group's active participants, named, with the role the API shows:
-- 'external', 'manager' (Owners and Admins, and the creator while a Member), or
-- the workspace role.
CREATE FUNCTION app.group_roster(g uuid) RETURNS TABLE (user_id uuid, display_name text,
                                                      role text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id, u.display_name,
           CASE WHEN p.participant_type = 'external' THEN 'external'
                WHEN m.role IN ('owner', 'admin')
                     OR (m.role = 'member' AND gr.created_by = p.user_id) THEN 'manager'
                ELSE m.role END
    FROM qrza.group_participants p
    JOIN qrza.groups gr ON gr.id = p.group_id
    JOIN qrza.users u ON u.id = p.user_id
    LEFT JOIN qrza.workspace_members m ON m.workspace_id = p.workspace_id
     AND m.user_id = p.user_id AND m.status = 'active'
    WHERE p.group_id = g
      AND p.status = 'active'
      AND gr.workspace_id = app.current_workspace()
      AND (p.participant_type = 'external' OR m.user_id IS NOT NULL)
      AND app.can_access_group(g)
$$;
"""

DEFINER_FUNCTIONS = (
    "app.group_invitation_for_token(bytea)",
    "app.group_invitation_preview(bytea)",
    "app.group_invitation_open(uuid)",
    "app.group_invitation_acceptable(uuid)",
    "app.group_invitation_accepted_now(uuid, uuid)",
    "app.workspace_member_email(public.citext)",
    "app.group_roster(uuid)",
)

GUARD_SQL = """
CREATE FUNCTION app.guard_group_invitation_write() RETURNS trigger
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

# 0010's guard, plus two ways back for the caller's own ended participation,
# through an invitation they accepted in this transaction: an external one is
# reactivated, and one that ended with their workspace membership becomes
# external (accepted_now holds only while the caller is no member of it).
GUARD_PARTICIPANT_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_participant_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        NEW.joined_at := now();
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    -- A former member's ended participation becomes external, nothing else
    -- changing, in the transaction that accepted their invitation to the group.
    IF OLD.participant_type = 'member' AND NEW.participant_type = 'external'
       AND OLD.status <> 'active' AND NEW.status = 'active'
       AND (NEW.workspace_id, NEW.group_id, NEW.user_id, NEW.joined_via, NEW.added_by,
            NEW.joined_at)
           IS NOT DISTINCT FROM
           (OLD.workspace_id, OLD.group_id, OLD.user_id, OLD.joined_via, OLD.added_by,
            OLD.joined_at)
       AND OLD.user_id = app.current_user_id()
       AND app.group_invitation_accepted_now(OLD.group_id, NULL) THEN
        IF NOT app.group_is_writable(OLD.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    IF NEW.workspace_id <> OLD.workspace_id OR NEW.group_id <> OLD.group_id
       OR NEW.user_id <> OLD.user_id OR NEW.joined_via <> OLD.joined_via
       OR NEW.added_by <> OLD.added_by OR NEW.joined_at <> OLD.joined_at
       OR NEW.participant_type <> OLD.participant_type THEN
        RAISE EXCEPTION 'participant history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- A participation outlived by its workspace membership ends with it, from
    -- end_former_member_participations, archived groups included.
    IF pg_trigger_depth() > 1 AND OLD.status = 'active' AND NEW.status IN ('left', 'removed')
       AND OLD.participant_type = 'member'
       AND app.membership_ended(OLD.workspace_id, OLD.user_id) THEN
        NEW.removed_at := now();
        RETURN NEW;
    END IF;
    IF NOT app.group_is_writable(OLD.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    -- removed_at is server-owned: it follows status.
    IF NEW.status = OLD.status THEN
        NEW.removed_at := OLD.removed_at;
        RETURN NEW;
    ELSIF NEW.status = 'active' THEN
        NEW.removed_at := NULL;
    ELSE
        NEW.removed_at := now();
    END IF;
    manager := app.is_group_manager(OLD.group_id);
    IF NEW.status = 'left' AND OLD.status = 'active'
       AND OLD.user_id = app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'removed' AND OLD.status = 'active'
       AND OLD.user_id <> app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'active' AND OLD.participant_type = 'member'
       AND app.is_active_member(OLD.workspace_id, OLD.user_id) THEN
        RETURN NEW;
    END IF;
    IF NEW.status = 'active' AND OLD.participant_type = 'external'
       AND OLD.user_id = app.current_user_id()
       AND app.group_invitation_accepted_now(OLD.group_id, NULL) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'not allowed to change this participant'
        USING ERRCODE = 'insufficient_privilege';
END $$;
"""

# As in 0010, for the downgrade.
PREVIOUS_GUARD_PARTICIPANT_WRITE_SQL = """
CREATE OR REPLACE FUNCTION app.guard_participant_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        NEW.joined_at := now();
        NEW.removed_at := NULL;
        RETURN NEW;
    END IF;
    IF NEW.workspace_id <> OLD.workspace_id OR NEW.group_id <> OLD.group_id
       OR NEW.user_id <> OLD.user_id OR NEW.joined_via <> OLD.joined_via
       OR NEW.added_by <> OLD.added_by OR NEW.joined_at <> OLD.joined_at
       OR NEW.participant_type <> OLD.participant_type THEN
        RAISE EXCEPTION 'participant history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF pg_trigger_depth() > 1 AND OLD.status = 'active' AND NEW.status IN ('left', 'removed')
       AND OLD.participant_type = 'member'
       AND app.membership_ended(OLD.workspace_id, OLD.user_id) THEN
        NEW.removed_at := now();
        RETURN NEW;
    END IF;
    IF NOT app.group_is_writable(OLD.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status = OLD.status THEN
        NEW.removed_at := OLD.removed_at;
        RETURN NEW;
    ELSIF NEW.status = 'active' THEN
        NEW.removed_at := NULL;
    ELSE
        NEW.removed_at := now();
    END IF;
    manager := app.is_group_manager(OLD.group_id);
    IF NEW.status = 'left' AND OLD.status = 'active'
       AND OLD.user_id = app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'removed' AND OLD.status = 'active'
       AND OLD.user_id <> app.current_user_id() THEN
        RETURN NEW;
    END IF;
    IF manager AND NEW.status = 'active' AND OLD.participant_type = 'member'
       AND app.is_active_member(OLD.workspace_id, OLD.user_id) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'not allowed to change this participant'
        USING ERRCODE = 'insufficient_privilege';
END $$;
"""

TRIGGERS_SQL = """
CREATE TRIGGER guard_group_invitation_write
    BEFORE INSERT OR UPDATE ON qrza.group_invitations
    FOR EACH ROW EXECUTE FUNCTION app.guard_group_invitation_write();
"""

# Managers write invitations of their groups; the invitee reaches only the one
# whose token they presented, and answering is the app's, never a report's.
POLICIES_SQL = """
CREATE POLICY group_invitations_insert ON qrza.group_invitations FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.is_group_manager(group_id)
        AND created_by = app.current_user_id()
        AND status = 'pending'
    );
CREATE POLICY group_invitations_update ON qrza.group_invitations FOR UPDATE
    USING (workspace_id = app.current_workspace() AND app.is_group_manager(group_id))
    WITH CHECK (workspace_id = app.current_workspace() AND app.is_group_manager(group_id));

CREATE POLICY group_invitations_invitee_select ON qrza.group_invitations FOR SELECT
    TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND token_hash = app.presented_group_invitation_hash()
        AND app.group_invitation_acceptable(id)
    );
CREATE POLICY group_invitations_invitee_update ON qrza.group_invitations FOR UPDATE
    TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND token_hash = app.presented_group_invitation_hash()
        AND app.group_invitation_acceptable(id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND token_hash = app.presented_group_invitation_hash()
        AND responded_by = app.current_user_id()
    );

DROP POLICY participants_insert ON qrza.group_participants;
CREATE POLICY participants_insert ON qrza.group_participants FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND status = 'active'
        AND (
            (participant_type = 'member' AND added_by = app.current_user_id()
             AND ((joined_via = 'creator' AND user_id = app.current_user_id()
                   AND app.has_role(ARRAY['owner', 'admin', 'member'])
                   AND app.group_is_unclaimed(group_id))
                  OR (joined_via = 'direct' AND app.is_group_manager(group_id)
                      AND app.is_active_member(workspace_id, user_id))))
            OR (participant_type = 'external' AND joined_via = 'invitation'
                AND user_id = app.current_user_id()
                AND app.group_invitation_accepted_now(group_id, added_by))
        )
    );

-- The invitee's own earlier participation (external, or ended with their
-- workspace membership), while rejoining it in the transaction that accepted an
-- invitation to that group.
CREATE POLICY participants_select_rejoining ON qrza.group_participants FOR SELECT
    TO qrza_app
    USING (
        workspace_id = app.current_workspace()
        AND user_id = app.current_user_id()
        AND app.group_invitation_accepted_now(group_id, NULL)
    );
"""

# As in 0004, for the downgrade.
PREVIOUS_POLICIES_SQL = """
DROP POLICY participants_select_rejoining ON qrza.group_participants;
DROP POLICY participants_insert ON qrza.group_participants;
CREATE POLICY participants_insert ON qrza.group_participants FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND added_by = app.current_user_id()
        AND status = 'active'
        AND participant_type = 'member'
        AND (
            (joined_via = 'creator' AND user_id = app.current_user_id()
                AND app.has_role(ARRAY['owner', 'admin', 'member'])
                AND app.group_is_unclaimed(group_id))
            OR (joined_via = 'direct' AND app.is_group_manager(group_id)
                AND app.is_active_member(workspace_id, user_id))
        )
    );

DROP POLICY group_invitations_invitee_update ON qrza.group_invitations;
DROP POLICY group_invitations_invitee_select ON qrza.group_invitations;
DROP POLICY group_invitations_update ON qrza.group_invitations;
DROP POLICY group_invitations_insert ON qrza.group_invitations;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(SCHEMA_SQL)
    op.execute("GRANT SELECT ON qrza.group_invitations TO qrza_policy")

    _run(PRESENTED_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {PRESENTED_FN} FROM PUBLIC")
    # The definer helpers below call it as qrza_policy.
    op.execute(f"GRANT EXECUTE ON FUNCTION {PRESENTED_FN} TO qrza_app, qrza_policy")

    # Same pattern as 0009: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(VALID_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {VALID_FN} FROM PUBLIC")
    op.execute(f"ALTER FUNCTION {VALID_FN} OWNER TO qrza_policy")
    _run(DEFINER_SQL)
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    # The guards that call the helpers run as the caller, owner included.
    # qrza_owner doesn't inherit qrza_policy's rights, so grant as qrza_policy.
    op.execute("SET LOCAL ROLE qrza_policy")
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_owner")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    _run(GUARD_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {GUARD_FN} FROM PUBLIC")
    _run(GUARD_PARTICIPANT_WRITE_SQL)
    _run(TRIGGERS_SQL)
    _run(POLICIES_SQL)
    op.execute("GRANT INSERT, UPDATE ON qrza.group_invitations TO qrza_app")


def downgrade() -> None:
    op.execute("REVOKE INSERT, UPDATE ON qrza.group_invitations FROM qrza_app")
    _run(PREVIOUS_POLICIES_SQL)
    op.execute("DROP TRIGGER guard_group_invitation_write ON qrza.group_invitations")
    _run(PREVIOUS_GUARD_PARTICIPANT_WRITE_SQL)
    op.execute(f"DROP FUNCTION {GUARD_FN}")
    for fn in reversed(DEFINER_FUNCTIONS):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute(f"DROP FUNCTION {VALID_FN}")
    op.execute(f"DROP FUNCTION {PRESENTED_FN}")
    op.execute("REVOKE SELECT ON qrza.group_invitations FROM qrza_policy")
    op.execute("DROP INDEX qrza.uq_group_invitations_pending")
    op.execute("ALTER TABLE qrza.group_invitations DROP COLUMN responded_by")
