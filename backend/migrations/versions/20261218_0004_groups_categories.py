"""Groups, participants, group invitations and categories with forced RLS.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18

Database Design Document sections 4.1 to 4.4 and 9.2. Groups are private: only
active participants see a group, its participants and (later) its money. Owners
and Admins may read other groups only while the request runs with oversight on.
Managing a group (rename, archive, add or remove people) is for its creator or
an Owner/Admin who participates in it. Direct addition is only for workspace
members; external participants join by invitation, which comes later.
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from qrza.core.sql import split_statements

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("groups", "group_participants", "group_invitations", "categories")

# PRD 7.4. Stable ids so every environment has the same system categories.
SYSTEM_CATEGORIES = (
    ("Food & Dining", "food", "#F97316"),
    ("Groceries", "groceries", "#84CC16"),
    ("Transport", "transport", "#0EA5E9"),
    ("Accommodation", "accommodation", "#8B5CF6"),
    ("Shopping", "shopping", "#EC4899"),
    ("Utilities", "utilities", "#EAB308"),
    ("Entertainment", "entertainment", "#F43F5E"),
    ("Healthcare", "healthcare", "#10B981"),
    ("Education", "education", "#6366F1"),
    ("Rent", "rent", "#A16207"),
    ("Travel", "travel", "#14B8A6"),
    ("Other", "other", "#64748B"),
)
CATEGORY_NAMESPACE = uuid.UUID("6f1d3c52-6b0e-4a43-9a51-6a2b8f0c4e11")

TABLES_SQL = """
CREATE TABLE qrza.groups (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES qrza.workspaces (id),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    description text CHECK (char_length(description) <= 500),
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    archived_at timestamptz,
    archived_by uuid REFERENCES qrza.users (id),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_groups_workspace_id_id UNIQUE (workspace_id, id),
    CONSTRAINT ck_groups_archived CHECK ((status = 'archived') = (archived_at IS NOT NULL))
);

CREATE TABLE qrza.group_participants (
    workspace_id uuid NOT NULL,
    group_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    participant_type text NOT NULL CHECK (participant_type IN ('member', 'external')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'removed', 'left')),
    added_by uuid NOT NULL REFERENCES qrza.users (id),
    joined_via text NOT NULL CHECK (joined_via IN ('creator', 'direct', 'invitation')),
    joined_at timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz,
    PRIMARY KEY (group_id, user_id),
    CONSTRAINT fk_group_participants_group FOREIGN KEY (workspace_id, group_id)
        REFERENCES qrza.groups (workspace_id, id),
    CONSTRAINT ck_group_participants_removed
        CHECK ((status = 'active') = (removed_at IS NULL))
);
CREATE INDEX ix_group_participants_user ON qrza.group_participants (workspace_id, user_id, status);

CREATE TABLE qrza.group_invitations (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    group_id uuid NOT NULL,
    invitee_email public.citext,
    invitee_user_id uuid REFERENCES qrza.users (id),
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'rejected', 'revoked', 'expired')),
    expires_at timestamptz NOT NULL,
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    responded_at timestamptz,
    CONSTRAINT fk_group_invitations_group FOREIGN KEY (workspace_id, group_id)
        REFERENCES qrza.groups (workspace_id, id),
    CONSTRAINT ck_group_invitations_invitee
        CHECK ((invitee_email IS NULL) <> (invitee_user_id IS NULL))
);
CREATE INDEX ix_group_invitations_group ON qrza.group_invitations (workspace_id, group_id, status);
CREATE INDEX ix_group_invitations_invitee_user ON qrza.group_invitations (invitee_user_id)
    WHERE invitee_user_id IS NOT NULL;

CREATE TABLE qrza.categories (
    id uuid PRIMARY KEY,
    workspace_id uuid REFERENCES qrza.workspaces (id),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 40),
    icon text NOT NULL CHECK (icon ~ '^[a-z0-9_-]{1,40}$'),
    color text NOT NULL CHECK (color ~ '^#[0-9A-F]{6}$'),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_by uuid REFERENCES qrza.users (id),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_categories_system CHECK ((workspace_id IS NULL) = (created_by IS NULL))
);
CREATE UNIQUE INDEX uq_categories_active_name ON qrza.categories (
    coalesce(workspace_id, '00000000-0000-0000-0000-000000000000'::uuid), lower(name)
) WHERE status = 'active';

CREATE TRIGGER touch_updated_at BEFORE UPDATE ON qrza.groups
    FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
CREATE TRIGGER touch_updated_at BEFORE UPDATE ON qrza.categories
    FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
"""

# Read-only, RLS-bypassing helpers owned by qrza_policy. Each answers only for
# the caller and only inside the current workspace.
HELPERS_SQL = """
CREATE FUNCTION app.is_group_participant(g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.group_participants p
        WHERE p.group_id = g
          AND p.workspace_id = app.current_workspace()
          AND p.user_id = app.current_user_id()
          AND p.status = 'active'
    )
$$;

CREATE FUNCTION app.is_group_manager(g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.is_group_participant(g) AND EXISTS (
        SELECT 1 FROM qrza.groups gr
        WHERE gr.id = g
          AND (gr.created_by = app.current_user_id()
               OR app.member_role(gr.workspace_id) IN ('owner', 'admin'))
    )
$$;

CREATE FUNCTION app.group_is_unclaimed(g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.groups gr
        WHERE gr.id = g
          AND gr.workspace_id = app.current_workspace()
          AND gr.created_by = app.current_user_id()
    ) AND NOT EXISTS (
        SELECT 1 FROM qrza.group_participants p WHERE p.group_id = g
    )
$$;

-- True when the caller takes part in any group of the current workspace, which
-- is what an external participant needs to read the workspace's categories.
CREATE FUNCTION app.participates_in_workspace() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.group_participants p
        WHERE p.workspace_id = app.current_workspace()
          AND p.user_id = app.current_user_id()
          AND p.status = 'active'
    )
$$;

CREATE FUNCTION app.shares_group_with(other uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1
        FROM qrza.group_participants mine
        JOIN qrza.group_participants theirs ON theirs.group_id = mine.group_id
        WHERE mine.user_id = app.current_user_id() AND mine.status = 'active'
          AND theirs.user_id = other AND theirs.status = 'active'
    )
$$;

-- Archived groups and workspaces are read-only (PRD 6.6, 19).
CREATE FUNCTION app.group_is_writable(g uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.groups gr JOIN qrza.workspaces w ON w.id = gr.workspace_id
        WHERE gr.id = g AND gr.status = 'active' AND w.status = 'active'
    )
$$;

CREATE FUNCTION app.workspace_is_writable(ws uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM qrza.workspaces w WHERE w.id = ws AND w.status = 'active')
$$;
"""

POLICY_HELPERS = (
    "app.is_group_participant(uuid)",
    "app.is_group_manager(uuid)",
    "app.group_is_unclaimed(uuid)",
    "app.participates_in_workspace()",
    "app.shares_group_with(uuid)",
    "app.group_is_writable(uuid)",
    "app.workspace_is_writable(uuid)",
)

# Run as the caller.
WRAPPERS_SQL = """
CREATE FUNCTION app.can_access_group(g uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT app.is_group_participant(g)
        OR (app.oversight_on() AND app.has_role(ARRAY['owner', 'admin']))
$$;

CREATE FUNCTION app.guard_group_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT app.workspace_is_writable(NEW.workspace_id) THEN
            RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id <> OLD.id OR NEW.workspace_id <> OLD.workspace_id
       OR NEW.created_by <> OLD.created_by OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'group identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NOT app.workspace_is_writable(OLD.workspace_id) THEN
        RAISE EXCEPTION 'the workspace is archived' USING ERRCODE = 'check_violation';
    END IF;
    -- An archived group only changes by being restored.
    IF OLD.status = 'archived' AND NEW.status = 'archived' THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- Participants: history is immutable. A participant may only leave; managers
-- may remove, or bring back a workspace member who left or was removed.
CREATE FUNCTION app.guard_participant_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    manager boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.workspace_id <> OLD.workspace_id OR NEW.group_id <> OLD.group_id
       OR NEW.user_id <> OLD.user_id OR NEW.joined_via <> OLD.joined_via
       OR NEW.added_by <> OLD.added_by OR NEW.joined_at <> OLD.joined_at
       OR NEW.participant_type <> OLD.participant_type THEN
        RAISE EXCEPTION 'participant history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NOT app.group_is_writable(OLD.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status = OLD.status THEN
        IF NEW.removed_at IS DISTINCT FROM OLD.removed_at THEN
            RAISE EXCEPTION 'participant history cannot be changed'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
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

CREATE FUNCTION app.guard_category_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.id <> OLD.id OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'category identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
"""

WRAPPER_FUNCTIONS = (
    "app.can_access_group(uuid)",
    "app.guard_group_write()",
    "app.guard_participant_write()",
    "app.guard_category_write()",
)

TRIGGERS_SQL = """
CREATE TRIGGER guard_group_write BEFORE INSERT OR UPDATE ON qrza.groups
    FOR EACH ROW EXECUTE FUNCTION app.guard_group_write();
CREATE TRIGGER guard_participant_write BEFORE INSERT OR UPDATE ON qrza.group_participants
    FOR EACH ROW EXECUTE FUNCTION app.guard_participant_write();
CREATE TRIGGER guard_category_write BEFORE UPDATE ON qrza.categories
    FOR EACH ROW EXECUTE FUNCTION app.guard_category_write();
"""

POLICIES_SQL = """
CREATE POLICY groups_select ON qrza.groups FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND (app.can_access_group(id) OR app.group_is_unclaimed(id))
    );
CREATE POLICY groups_insert ON qrza.groups FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND status = 'active'
        AND app.has_role(ARRAY['owner', 'admin', 'member'])
    );
CREATE POLICY groups_update ON qrza.groups FOR UPDATE
    USING (workspace_id = app.current_workspace() AND app.is_group_manager(id))
    WITH CHECK (workspace_id = app.current_workspace() AND app.is_group_manager(id));

CREATE POLICY participants_select ON qrza.group_participants FOR SELECT
    USING (workspace_id = app.current_workspace() AND app.can_access_group(group_id));
CREATE POLICY participants_insert ON qrza.group_participants FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND added_by = app.current_user_id()
        AND status = 'active'
        AND participant_type = 'member'
        AND (
            (joined_via = 'creator' AND user_id = app.current_user_id()
                AND app.group_is_unclaimed(group_id))
            OR (joined_via = 'direct' AND app.is_group_manager(group_id)
                AND app.is_active_member(workspace_id, user_id))
        )
    );
CREATE POLICY participants_update ON qrza.group_participants FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND (app.is_group_manager(group_id) OR user_id = app.current_user_id())
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND (app.is_group_manager(group_id) OR user_id = app.current_user_id())
    );

CREATE POLICY group_invitations_managers ON qrza.group_invitations FOR ALL
    USING (workspace_id = app.current_workspace() AND app.is_group_manager(group_id))
    WITH CHECK (
        workspace_id = app.current_workspace() AND app.is_group_manager(group_id)
        AND created_by = app.current_user_id()
    );

CREATE POLICY categories_select ON qrza.categories FOR SELECT
    USING (
        workspace_id IS NULL
        OR (workspace_id = app.current_workspace()
            AND (app.is_member() OR app.participates_in_workspace()))
    );
CREATE POLICY categories_insert ON qrza.categories FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND app.has_role(ARRAY['owner', 'admin'])
        AND app.workspace_is_writable(workspace_id)
    );
CREATE POLICY categories_update ON qrza.categories FOR UPDATE
    USING (workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner', 'admin']))
    WITH CHECK (
        workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner', 'admin'])
    );

-- Profiles: also visible to people you share a group with (external participants).
DROP POLICY users_select ON qrza.users;
CREATE POLICY users_select ON qrza.users FOR SELECT
    USING (
        id = app.current_user_id()
        OR app.shares_workspace_with(id)
        OR app.shares_group_with(id)
    );
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLES_SQL)

    # System categories are written before RLS is forced: no policy lets
    # anyone write a row without a workspace.
    for name, icon, color in SYSTEM_CATEGORIES:
        category_id = uuid.uuid5(CATEGORY_NAMESPACE, name)
        op.execute(
            sa.text(
                "INSERT INTO qrza.categories (id, name, icon, color)"
                " VALUES (:id, :name, :icon, :color)"
            ).bindparams(id=category_id, name=name, icon=icon, color=color)
        )

    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute("GRANT SELECT ON qrza.groups, qrza.group_participants TO qrza_policy")
    _run(HELPERS_SQL)
    _run(WRAPPERS_SQL)
    for fn in (*POLICY_HELPERS, *WRAPPER_FUNCTIONS):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    for fn in (*POLICY_HELPERS, "app.can_access_group(uuid)"):
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app, qrza_readonly")
    for fn in POLICY_HELPERS:
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    _run(TRIGGERS_SQL)

    for table in TABLES:
        op.execute(f"ALTER TABLE qrza.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _run(POLICIES_SQL)

    tables = ", ".join(f"qrza.{t}" for t in TABLES)
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {tables} TO qrza_app")
    op.execute(f"GRANT SELECT ON {tables} TO qrza_readonly")


def downgrade() -> None:
    op.execute("DROP POLICY users_select ON qrza.users")
    op.execute(
        "CREATE POLICY users_select ON qrza.users FOR SELECT"
        " USING (id = app.current_user_id() OR app.shares_workspace_with(id))"
    )
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE qrza.{table}")
    for fn in (*WRAPPER_FUNCTIONS, *POLICY_HELPERS):
        op.execute(f"DROP FUNCTION {fn}")
