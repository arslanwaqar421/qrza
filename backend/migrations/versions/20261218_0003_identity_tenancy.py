"""Identity and tenancy tables with forced Row-Level Security.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18

Tables from the Database Design Document sections 3.1 to 3.8; policies from
section 9. The helper functions that policies call are owned by ``qrza_policy``
(BYPASSRLS) so they can read ``workspace_members`` without recursing into its own
policy. They only read, pin their search_path and are executable by the app roles
only. ``qrza_app`` gets SELECT, INSERT and UPDATE, never DELETE, and cannot read
``users.password_hash``: sign-in reads it through ``app.auth_user_for_login``.
BEFORE UPDATE triggers, which run as the caller, enforce the API spec's role
matrix where a policy cannot compare the old row with the new one.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "users",
    "auth_identities",
    "auth_sessions",
    "auth_tokens",
    "workspaces",
    "workspace_members",
    "workspace_invitations",
    "ownership_transfers",
)

# Every users column except password_hash.
USER_COLUMNS = (
    "id, email, email_verified_at, display_name, phone_e164, status, token_version,"
    " onboarding_completed_at, last_active_workspace_id, locale, created_at, updated_at"
)

# email, email_verified_at and status change only through dedicated flows (later).
USER_INSERT_COLUMNS = "id, email, password_hash, display_name, phone_e164, locale"
USER_UPDATE_COLUMNS = (
    "display_name, phone_e164, locale, onboarding_completed_at, last_active_workspace_id,"
    " password_hash, token_version, updated_at"
)

# Credentials and sessions stay out of reports.
NO_REPORT_TABLES = ("users", "auth_identities", "auth_sessions", "auth_tokens")

TABLES_SQL = """
CREATE FUNCTION app.touch_updated_at() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$;

CREATE TABLE qrza.users (
    id uuid PRIMARY KEY,
    email public.citext UNIQUE,
    email_verified_at timestamptz,
    password_hash text,
    display_name text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 60),
    phone_e164 text UNIQUE CHECK (phone_e164 ~ '^\\+[1-9][0-9]{7,14}$'),
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'deactivated', 'deletion_requested', 'anonymized')),
    token_version integer NOT NULL DEFAULT 1 CHECK (token_version > 0),
    onboarding_completed_at timestamptz,
    last_active_workspace_id uuid,
    locale text NOT NULL DEFAULT 'en' CHECK (char_length(locale) <= 16),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE qrza.auth_identities (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    provider text NOT NULL CHECK (provider IN ('google', 'apple')),
    provider_subject text NOT NULL CHECK (char_length(provider_subject) <= 255),
    provider_email public.citext,
    linked_at timestamptz NOT NULL DEFAULT now(),
    unlinked_at timestamptz,
    UNIQUE (provider, provider_subject)
);
CREATE INDEX ix_auth_identities_user_id ON qrza.auth_identities (user_id);

CREATE TABLE qrza.auth_sessions (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    family_id uuid NOT NULL,
    refresh_token_hash bytea NOT NULL UNIQUE CHECK (octet_length(refresh_token_hash) = 32),
    previous_token_hash bytea CHECK (octet_length(previous_token_hash) = 32),
    device_name text CHECK (char_length(device_name) <= 100),
    platform text CHECK (platform IN ('ios', 'android', 'web')),
    ip_address inet,
    user_agent text CHECK (char_length(user_agent) <= 512),
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_reason text CHECK (revoked_reason IN (
        'logout', 'logout_all', 'password_change', 'reuse_detected', 'admin', 'deactivated'
    )),
    CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))
);
CREATE INDEX ix_auth_sessions_user_id ON qrza.auth_sessions (user_id);
CREATE INDEX ix_auth_sessions_family_id ON qrza.auth_sessions (family_id);
CREATE INDEX ix_auth_sessions_previous_token_hash
    ON qrza.auth_sessions (previous_token_hash) WHERE previous_token_hash IS NOT NULL;

CREATE TABLE qrza.auth_tokens (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    purpose text NOT NULL
        CHECK (purpose IN ('email_verification', 'password_reset', 'account_link')),
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_auth_tokens_user_id ON qrza.auth_tokens (user_id);

CREATE TABLE qrza.workspaces (
    id uuid PRIMARY KEY,
    type text NOT NULL CHECK (type IN ('personal', 'organization')),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    description text CHECK (char_length(description) <= 500),
    base_currency char(3) NOT NULL DEFAULT 'PKR' CHECK (base_currency ~ '^[A-Z]{3}$'),
    currency_locked_at timestamptz,
    owner_user_id uuid NOT NULL REFERENCES qrza.users (id),
    personal_owner_id uuid UNIQUE REFERENCES qrza.users (id),
    settlement_policy text NOT NULL DEFAULT 'automatic'
        CHECK (settlement_policy IN ('automatic', 'recipient_confirmation')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    archived_at timestamptz,
    archived_by uuid REFERENCES qrza.users (id),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_workspaces_personal_owner
        CHECK ((type = 'personal') = (personal_owner_id IS NOT NULL)),
    CONSTRAINT ck_workspaces_personal_active CHECK (type <> 'personal' OR status = 'active'),
    CONSTRAINT ck_workspaces_archived
        CHECK ((status = 'archived') = (archived_at IS NOT NULL))
);

ALTER TABLE qrza.users ADD CONSTRAINT fk_users_last_active_workspace_id_workspaces
    FOREIGN KEY (last_active_workspace_id) REFERENCES qrza.workspaces (id);

CREATE TABLE qrza.workspace_members (
    workspace_id uuid NOT NULL REFERENCES qrza.workspaces (id),
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    role text NOT NULL CHECK (role IN ('owner', 'admin', 'member', 'viewer')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'left', 'removed')),
    joined_via text NOT NULL
        CHECK (joined_via IN ('created', 'email_invitation', 'link_invitation', 'direct')),
    invited_by uuid REFERENCES qrza.users (id),
    joined_at timestamptz NOT NULL DEFAULT now(),
    left_at timestamptz,
    PRIMARY KEY (workspace_id, user_id),
    CHECK ((status = 'active') = (left_at IS NULL)),
    -- Deferred so a future ownership transfer can swap two rows in one transaction.
    CONSTRAINT one_owner_per_workspace EXCLUDE (workspace_id WITH =)
        WHERE (role = 'owner' AND status = 'active') DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX ix_workspace_members_user_id ON qrza.workspace_members (user_id)
    WHERE status = 'active';

CREATE TABLE qrza.workspace_invitations (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES qrza.workspaces (id),
    kind text NOT NULL CHECK (kind IN ('email', 'link')),
    email public.citext,
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
    role text NOT NULL CHECK (role IN ('admin', 'member', 'viewer')),
    max_uses integer CHECK (max_uses > 0),
    use_count integer NOT NULL DEFAULT 0 CHECK (use_count >= 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN (
        'pending', 'accepted', 'rejected', 'revoked', 'expired', 'exhausted'
    )),
    expires_at timestamptz NOT NULL,
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    responded_by uuid REFERENCES qrza.users (id),
    responded_at timestamptz,
    CHECK ((kind = 'email') = (email IS NOT NULL)),
    CHECK (kind <> 'email' OR max_uses = 1),
    CHECK (max_uses IS NULL OR use_count <= max_uses)
);
CREATE INDEX ix_workspace_invitations_workspace_id
    ON qrza.workspace_invitations (workspace_id, status);
CREATE INDEX ix_workspace_invitations_email
    ON qrza.workspace_invitations (email) WHERE email IS NOT NULL;

CREATE TABLE qrza.ownership_transfers (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES qrza.workspaces (id),
    from_user_id uuid NOT NULL REFERENCES qrza.users (id),
    to_user_id uuid NOT NULL REFERENCES qrza.users (id),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled', 'expired')),
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    responded_at timestamptz,
    CHECK (from_user_id <> to_user_id)
);
CREATE UNIQUE INDEX one_pending_transfer_per_workspace ON qrza.ownership_transfers (workspace_id)
    WHERE status = 'pending';
CREATE INDEX ix_ownership_transfers_to_user_id ON qrza.ownership_transfers (to_user_id);

CREATE TRIGGER touch_updated_at BEFORE UPDATE ON qrza.users
    FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
CREATE TRIGGER touch_updated_at BEFORE UPDATE ON qrza.workspaces
    FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();
"""

# Read-only helpers that bypass RLS. Each takes no input that widens what it
# reads beyond the caller's own identity, except the two sign-in lookups, which
# exist precisely to find a row before the user is known.
HELPERS_SQL = """
CREATE FUNCTION app.member_role(ws uuid) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT m.role FROM qrza.workspace_members m
    WHERE m.workspace_id = ws
      AND m.user_id = app.current_user_id()
      AND m.status = 'active'
$$;

CREATE FUNCTION app.workspace_is_unclaimed(ws uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.workspaces w
        WHERE w.id = ws AND w.created_by = app.current_user_id()
    ) AND NOT EXISTS (
        SELECT 1 FROM qrza.workspace_members m WHERE m.workspace_id = ws
    )
$$;

CREATE FUNCTION app.shares_workspace_with(other uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1
        FROM qrza.workspace_members mine
        JOIN qrza.workspace_members theirs ON theirs.workspace_id = mine.workspace_id
        WHERE mine.user_id = app.current_user_id() AND mine.status = 'active'
          AND theirs.user_id = other AND theirs.status = 'active'
    )
$$;

-- Answers only for a workspace the caller is an active member of.
CREATE FUNCTION app.is_active_member(ws uuid, member uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.member_role(ws) IS NOT NULL AND EXISTS (
        SELECT 1 FROM qrza.workspace_members m
        WHERE m.workspace_id = ws AND m.user_id = member AND m.status = 'active'
    )
$$;

CREATE FUNCTION app.auth_user_for_login(p_email public.citext)
RETURNS TABLE (id uuid, password_hash text, status text, email_verified_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id, u.password_hash, u.status, u.email_verified_at
    FROM qrza.users u
    WHERE u.email OPERATOR(public.=) p_email
$$;

CREATE FUNCTION app.auth_session_for_refresh(p_token_hash bytea)
RETURNS TABLE (
    id uuid, user_id uuid, family_id uuid, expires_at timestamptz,
    revoked_at timestamptz, is_current boolean
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT s.id, s.user_id, s.family_id, s.expires_at, s.revoked_at,
           s.refresh_token_hash = p_token_hash
    FROM qrza.auth_sessions s
    WHERE s.refresh_token_hash = p_token_hash OR s.previous_token_hash = p_token_hash
    ORDER BY s.refresh_token_hash = p_token_hash DESC
    LIMIT 1
$$;

-- Deferred check: every workspace, archived ones too, has exactly one active
-- Owner, and workspaces.owner_user_id names that Owner.
CREATE FUNCTION app.check_workspace_owner() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    ws uuid;
    ws_owner uuid;
    owners uuid[];
BEGIN
    IF TG_TABLE_NAME = 'workspaces' THEN
        ws := NEW.id;
    ELSE
        ws := NEW.workspace_id;
    END IF;
    SELECT w.owner_user_id INTO ws_owner FROM qrza.workspaces w WHERE w.id = ws;
    SELECT array_agg(m.user_id) INTO owners
    FROM qrza.workspace_members m
    WHERE m.workspace_id = ws AND m.role = 'owner' AND m.status = 'active';
    IF owners IS NULL OR cardinality(owners) <> 1 OR owners[1] <> ws_owner THEN
        RAISE EXCEPTION 'workspace % must have exactly one active owner', ws
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END $$;
"""

POLICY_HELPERS = (
    "app.member_role(uuid)",
    "app.workspace_is_unclaimed(uuid)",
    "app.shares_workspace_with(uuid)",
    "app.is_active_member(uuid, uuid)",
    "app.auth_user_for_login(public.citext)",
    "app.auth_session_for_refresh(bytea)",
    "app.check_workspace_owner()",
)

# Plain wrappers: they run as the caller and only call the helpers above.
WRAPPERS_SQL_FUNCTIONS = """
CREATE FUNCTION app.is_member() RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT app.member_role(app.current_workspace()) IS NOT NULL
$$;

CREATE FUNCTION app.has_role(roles text[]) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(app.member_role(app.current_workspace()) = ANY (roles), false)
$$;

-- The role matrix for workspace_members (API spec). Fires on plain UPDATE and on
-- the UPDATE arm of INSERT ... ON CONFLICT. 'owner' only moves through an
-- ownership transfer, which this function does not allow yet.
CREATE FUNCTION app.guard_member_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    caller_role text := app.member_role(OLD.workspace_id);
    manages_target boolean := caller_role = 'owner'
        OR (caller_role = 'admin' AND OLD.role IN ('member', 'viewer'));
BEGIN
    IF (NEW.workspace_id, NEW.user_id, NEW.joined_via, NEW.invited_by, NEW.joined_at)
       IS DISTINCT FROM
       (OLD.workspace_id, OLD.user_id, OLD.joined_via, OLD.invited_by, OLD.joined_at) THEN
        RAISE EXCEPTION 'membership history cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- Rejoining comes with invitations; until then an ended membership is final.
    IF OLD.status <> 'active' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'an ended membership cannot be changed'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.role IS DISTINCT FROM OLD.role
       AND ('owner' IN (OLD.role, NEW.role) OR NOT coalesce(manages_target, false)
            OR (caller_role = 'admin' AND NEW.role NOT IN ('member', 'viewer'))) THEN
        RAISE EXCEPTION 'not allowed to change this member''s role'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF OLD.role = 'owner' THEN
            RAISE EXCEPTION 'the owner cannot leave or be removed'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF NEW.status = 'left' AND NEW.user_id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'only the member can leave'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF NEW.status = 'removed' AND NOT coalesce(manages_target, false) THEN
            RAISE EXCEPTION 'not allowed to remove this member'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    RETURN NEW;
END $$;

-- Only the Owner archives, restores or (later, by transfer) changes owner_user_id;
-- an Admin may edit the workspace's details. Identity columns never change.
CREATE FUNCTION app.guard_workspace_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.id, NEW.type, NEW.personal_owner_id, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.type, OLD.personal_owner_id, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'workspace identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (NEW.status, NEW.archived_at, NEW.archived_by, NEW.owner_user_id, NEW.currency_locked_at)
       IS DISTINCT FROM
       (OLD.status, OLD.archived_at, OLD.archived_by, OLD.owner_user_id, OLD.currency_locked_at)
       AND app.member_role(OLD.id) IS DISTINCT FROM 'owner' THEN
        RAISE EXCEPTION 'only the owner can archive, restore or hand over a workspace'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

-- A lower token_version would revive access tokens that were revoked.
CREATE FUNCTION app.guard_user_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.token_version < OLD.token_version THEN
        RAISE EXCEPTION 'token_version can only increase'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

-- For now the only change is the Owner cancelling a pending transfer; accepting
-- and declining come with the transfer feature.
CREATE FUNCTION app.guard_transfer_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.status <> 'pending' OR NEW.status <> 'cancelled'
       OR (NEW.id, NEW.workspace_id, NEW.from_user_id, NEW.to_user_id,
           NEW.expires_at, NEW.created_at)
          IS DISTINCT FROM
          (OLD.id, OLD.workspace_id, OLD.from_user_id, OLD.to_user_id,
           OLD.expires_at, OLD.created_at) THEN
        RAISE EXCEPTION 'only cancelling a pending transfer is allowed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
"""

TRIGGERS_SQL = """
CREATE TRIGGER guard_member_update BEFORE UPDATE ON qrza.workspace_members
    FOR EACH ROW EXECUTE FUNCTION app.guard_member_update();
CREATE TRIGGER guard_workspace_update BEFORE UPDATE ON qrza.workspaces
    FOR EACH ROW EXECUTE FUNCTION app.guard_workspace_update();
CREATE TRIGGER guard_user_update BEFORE UPDATE ON qrza.users
    FOR EACH ROW EXECUTE FUNCTION app.guard_user_update();
CREATE TRIGGER guard_transfer_update BEFORE UPDATE ON qrza.ownership_transfers
    FOR EACH ROW EXECUTE FUNCTION app.guard_transfer_update();

CREATE CONSTRAINT TRIGGER check_workspace_owner
    AFTER INSERT OR UPDATE ON qrza.workspaces
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION app.check_workspace_owner();
CREATE CONSTRAINT TRIGGER check_workspace_owner
    AFTER INSERT OR UPDATE ON qrza.workspace_members
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION app.check_workspace_owner();
"""

WRAPPER_FUNCTIONS = (
    "app.is_member()",
    "app.has_role(text[])",
    "app.touch_updated_at()",
    "app.guard_member_update()",
    "app.guard_workspace_update()",
    "app.guard_user_update()",
    "app.guard_transfer_update()",
)

POLICIES_SQL = """
-- Users: your own row, and the profiles of people you share a workspace with.
CREATE POLICY users_select ON qrza.users FOR SELECT
    USING (id = app.current_user_id() OR app.shares_workspace_with(id));
CREATE POLICY users_insert ON qrza.users FOR INSERT
    WITH CHECK (id = app.current_user_id());
CREATE POLICY users_update ON qrza.users FOR UPDATE
    USING (id = app.current_user_id()) WITH CHECK (id = app.current_user_id());

CREATE POLICY own_rows ON qrza.auth_identities FOR ALL
    USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id());
CREATE POLICY own_rows ON qrza.auth_sessions FOR ALL
    USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id());
CREATE POLICY own_rows ON qrza.auth_tokens FOR ALL
    USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id());

-- Workspaces: visible to their active members (so "my workspaces" can be
-- listed), and to their creator until the Owner row exists. A new workspace
-- starts active, unlocked, at version 1 and stamped now: archive, lock and
-- history columns only move through the guarded UPDATE paths.
CREATE POLICY workspaces_select ON qrza.workspaces FOR SELECT
    USING (app.member_role(id) IS NOT NULL OR app.workspace_is_unclaimed(id));
CREATE POLICY workspaces_insert ON qrza.workspaces FOR INSERT
    WITH CHECK (
        created_by = app.current_user_id()
        AND owner_user_id = app.current_user_id()
        AND (personal_owner_id IS NULL OR personal_owner_id = app.current_user_id())
        AND status = 'active' AND archived_at IS NULL AND archived_by IS NULL
        AND currency_locked_at IS NULL AND version = 1
        AND created_at = now() AND updated_at = now()
    );
CREATE POLICY workspaces_update ON qrza.workspaces FOR UPDATE
    USING (id = app.current_workspace() AND app.has_role(ARRAY['owner', 'admin']))
    WITH CHECK (id = app.current_workspace() AND app.has_role(ARRAY['owner', 'admin']));

-- Members: everyone in the current workspace, plus your own memberships.
CREATE POLICY members_select ON qrza.workspace_members FOR SELECT
    USING (
        (workspace_id = app.current_workspace() AND app.is_member())
        OR user_id = app.current_user_id()
    );
-- The only way in for now is creating the workspace: invitations and transfers
-- will add their own paths, so one user can never insert another's membership.
CREATE POLICY members_insert ON qrza.workspace_members FOR INSERT
    WITH CHECK (
        user_id = app.current_user_id() AND role = 'owner'
        AND joined_via = 'created' AND app.workspace_is_unclaimed(workspace_id)
    );
-- Who may touch which row; guard_member_update enforces what may change.
CREATE POLICY members_update ON qrza.workspace_members FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner'])
             OR (app.has_role(ARRAY['admin']) AND role <> 'owner')
             OR user_id = app.current_user_id())
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner'])
             OR (app.has_role(ARRAY['admin']) AND role <> 'owner')
             OR (user_id = app.current_user_id() AND status = 'left'))
    );

CREATE POLICY invitations_managers ON qrza.workspace_invitations FOR ALL
    USING (workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner', 'admin']))
    WITH CHECK (
        workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner', 'admin'])
    );

CREATE POLICY transfers_select ON qrza.ownership_transfers FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND (app.has_role(ARRAY['owner']) OR to_user_id = app.current_user_id())
    );
CREATE POLICY transfers_insert ON qrza.ownership_transfers FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner'])
        AND from_user_id = app.current_user_id()
        AND app.is_active_member(workspace_id, to_user_id)
        AND status = 'pending' AND responded_at IS NULL
    );
CREATE POLICY transfers_update ON qrza.ownership_transfers FOR UPDATE
    USING (workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner']))
    WITH CHECK (workspace_id = app.current_workspace() AND app.has_role(ARRAY['owner']));
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLES_SQL)

    # qrza_policy needs CREATE on the schema to own functions in it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(
        "GRANT SELECT ON qrza.users, qrza.auth_sessions, qrza.workspaces,"
        " qrza.workspace_members TO qrza_policy"
    )
    _run(HELPERS_SQL)
    _run(WRAPPERS_SQL_FUNCTIONS)
    app_functions = (*POLICY_HELPERS[:-1], "app.is_member()", "app.has_role(text[])")
    # Reports read through the same policies, so they need the same helpers, but
    # never the sign-in lookups or the INSERT-only membership check.
    not_for_reports = (
        "app.auth_user_for_login(public.citext)",
        "app.auth_session_for_refresh(bytea)",
        "app.is_active_member(uuid, uuid)",
    )
    for fn in (*POLICY_HELPERS, *WRAPPER_FUNCTIONS):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    for fn in app_functions:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        if fn not in not_for_reports:
            op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_readonly")
    # Grants above survive the owner change, with qrza_policy as the grantor.
    for fn in POLICY_HELPERS:
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    # The table owner needs EXECUTE to attach the deferred trigger (firing it
    # needs none). qrza_owner doesn't inherit qrza_policy's rights, so grant as it.
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute("GRANT EXECUTE ON FUNCTION app.check_workspace_owner() TO qrza_owner")
    op.execute("SET LOCAL ROLE qrza_owner")
    # qrza_policy only needed CREATE to take ownership; it never creates anything.
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    _run(TRIGGERS_SQL)

    for table in TABLES:
        op.execute(f"ALTER TABLE qrza.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _run(POLICIES_SQL)

    others = ", ".join(f"qrza.{t}" for t in TABLES if t != "users")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {others} TO qrza_app")
    reports = ", ".join(f"qrza.{t}" for t in TABLES if t not in NO_REPORT_TABLES)
    op.execute(f"GRANT SELECT ON {reports} TO qrza_readonly")
    op.execute(f"GRANT SELECT ({USER_COLUMNS}) ON qrza.users TO qrza_app, qrza_readonly")
    op.execute(f"GRANT INSERT ({USER_INSERT_COLUMNS}) ON qrza.users TO qrza_app")
    op.execute(f"GRANT UPDATE ({USER_UPDATE_COLUMNS}) ON qrza.users TO qrza_app")


def downgrade() -> None:
    for table in reversed(TABLES):
        if table == "workspaces":
            op.execute(
                "ALTER TABLE qrza.users"
                " DROP CONSTRAINT fk_users_last_active_workspace_id_workspaces"
            )
        op.execute(f"DROP TABLE qrza.{table}")
    for fn in (
        "app.guard_transfer_update()",
        "app.guard_user_update()",
        "app.guard_workspace_update()",
        "app.guard_member_update()",
        "app.has_role(text[])",
        "app.is_member()",
        *POLICY_HELPERS,
        "app.touch_updated_at()",
    ):
        op.execute(f"DROP FUNCTION {fn}")
