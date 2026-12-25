"""Account deletion: request it, and cancel it within 30 days.

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-25

A user asks for their account to be deleted (``users.status`` becomes
``deletion_requested``) and can take it back for 30 days by signing in again and
confirming with a short-lived ticket, like reactivation (0052). Erasing the data
once the 30 days are over is 0056.

- ``users.deletion_requested_at`` is stamped and cleared by ``guard_user_update``
  whenever the status changes; ``qrza_app`` may not write it.
- ``auth_tokens.purpose`` also accepts ``deletion_cancellation`` (10 minutes, set by
  the database). A reactivation ticket cannot cancel a deletion, or the reverse.
- ``app.owns_active_organization()`` and ``app.own_deletion_at()`` (read-only,
  SECURITY DEFINER, owned by qrza_policy) answer about ``app.current_user_id()``
  only: do they own an active organization workspace, and when does their
  requested deletion take effect.
- ``app.deletion_ticket_owner`` is ``app.reactivation_ticket_owner`` for a live
  cancellation ticket of a user whose 30 days are not over.
- ``guard_user_update`` additionally accepts, for the user in context, ``active`` to
  ``deletion_requested`` (no open balances, no active organization workspace
  owned) and ``deletion_requested`` to ``active`` in the transaction that redeemed a
  cancellation ticket issued by an earlier one, before the 30 days are over.

The downgrade makes accounts waiting for deletion active again.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0054"
down_revision: str | Sequence[str] | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFINER_FNS = (
    "app.owns_active_organization()",
    "app.own_deletion_at()",
    "app.deletion_ticket_owner(bytea)",
)

DEFINER_SQL = """
-- Does the context user own an active organization workspace?
CREATE FUNCTION app.owns_active_organization() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.workspaces w
        WHERE w.owner_user_id = app.current_user_id()
          AND w.type = 'organization'
          AND w.status = 'active'
    )
$$;

-- When the context user's requested deletion takes effect; null if none is.
CREATE FUNCTION app.own_deletion_at() RETURNS timestamptz
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.deletion_requested_at + interval '30 days' FROM qrza.users u
    WHERE u.id = app.current_user_id() AND u.status = 'deletion_requested'
$$;

-- The user a live (unused, unexpired) cancellation ticket belongs to, while their
-- deletion can still be cancelled.
CREATE FUNCTION app.deletion_ticket_owner(p_token_hash bytea) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT t.user_id FROM qrza.auth_tokens t
    JOIN qrza.users u ON u.id = t.user_id
    WHERE t.token_hash = p_token_hash
      AND t.purpose = 'deletion_cancellation'
      AND t.used_at IS NULL
      AND t.expires_at > now()
      AND u.status = 'deletion_requested'
      AND u.deletion_requested_at > now() - interval '30 days'
$$;
"""

ROW_GUARD_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.guard_auth_token_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        -- Server-owned, whatever was sent.
        NEW.created_at := now();
        NEW.used_at := NULL;
        IF NEW.purpose = 'email_verification' THEN
            NEW.expires_at := now() + interval '24 hours';
        ELSIF NEW.purpose = 'password_reset' THEN
            NEW.expires_at := now() + interval '30 minutes';
        ELSIF NEW.purpose = 'reactivation' THEN
            NEW.expires_at := now() + interval '10 minutes';{cancellation}
        ELSE
            -- No lifetime is defined for any other purpose yet, so none is issued.
            RAISE EXCEPTION 'no token of purpose % can be issued', NEW.purpose
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.user_id, NEW.purpose, NEW.token_hash, NEW.created_at, NEW.email::text)
       IS DISTINCT FROM
       (OLD.id, OLD.user_id, OLD.purpose, OLD.token_hash, OLD.created_at, OLD.email::text) THEN
        RAISE EXCEPTION 'a token cannot be rewritten'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.used_at IS DISTINCT FROM OLD.used_at THEN
        IF OLD.used_at IS NOT NULL OR NEW.used_at IS NULL OR OLD.expires_at <= now() THEN
            RAISE EXCEPTION 'a token is used once, before it expires'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        NEW.used_at := now();
    END IF;
    IF NEW.expires_at > OLD.expires_at THEN
        RAISE EXCEPTION 'a token''s expiry can only be brought forward'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$
"""

CANCELLATION_BRANCH = """
        ELSIF NEW.purpose = 'deletion_cancellation' THEN
            NEW.expires_at := now() + interval '10 minutes';"""

GUARD_USER_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.guard_user_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.token_version < OLD.token_version THEN
        RAISE EXCEPTION 'token_version can only increase'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.email_verified_at IS DISTINCT FROM OLD.email_verified_at THEN
        IF OLD.email_verified_at IS NOT NULL THEN
            -- Verified stays verified, at the time it first was.
            NEW.email_verified_at := OLD.email_verified_at;
        ELSIF NOT (EXISTS (
            SELECT 1 FROM qrza.auth_tokens t
            WHERE t.user_id = OLD.id
              AND t.purpose = 'email_verification'
              AND t.used_at = now()
              -- Issued by an earlier transaction: one that mints its own token
              -- and redeems it at once proves nothing.
              AND t.created_at < now()
              AND t.email OPERATOR(public.=) OLD.email
        ) OR (
            OLD.created_at = now() AND EXISTS (
                SELECT 1 FROM qrza.auth_identities i
                WHERE i.user_id = OLD.id
                  AND i.linked_at = now()
                  AND i.unlinked_at IS NULL
                  AND i.provider_email OPERATOR(public.=) OLD.email
            )
        )) OR NEW.email::text IS DISTINCT FROM OLD.email::text THEN
            RAISE EXCEPTION 'an email is verified only with a verification token'
                USING ERRCODE = 'insufficient_privilege';
        ELSE
            NEW.email_verified_at := now();
        END IF;
    END IF;
    -- Only a workspace the user is an active member of can be remembered (the
    -- app always writes with that user in context; users_update allows nothing
    -- else to qrza_app).
    IF NEW.last_active_workspace_id IS DISTINCT FROM OLD.last_active_workspace_id
       AND NEW.last_active_workspace_id IS NOT NULL
       AND app.current_user_id() IS NOT NULL
       AND NOT app.is_active_member(NEW.last_active_workspace_id, OLD.id) THEN
        RAISE EXCEPTION 'not a workspace of this user'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- Onboarding is done once, at the time it first was.
    IF NEW.onboarding_completed_at IS DISTINCT FROM OLD.onboarding_completed_at THEN
        NEW.onboarding_completed_at := coalesce(OLD.onboarding_completed_at, now());
    END IF;{status_rule}
    RETURN NEW;
END $$
"""

STATUS_RULE = """
    -- The caller's own account only goes active -> deactivated or active ->
    -- deletion_requested (with no open balances, and for a deletion owning no
    -- active organization workspace), and back to active with the matching ticket
    -- redeemed in this transaction (for a deletion, within its 30 days). Nothing
    -- else about status is written by the app (a write without a user in context
    -- is the owner's, not the app's).
    IF NEW.status IS DISTINCT FROM OLD.status AND app.current_user_id() IS NOT NULL THEN
        IF OLD.id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'status changes only for the user in context'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF OLD.status = 'active' AND NEW.status = 'deactivated' THEN
            IF app.user_has_open_balances() THEN
                RAISE EXCEPTION 'open_balances: settle or cancel them before deactivating'
                    USING ERRCODE = 'check_violation';
            END IF;
        ELSIF OLD.status = 'active' AND NEW.status = 'deletion_requested' THEN
            IF app.user_has_open_balances() THEN
                RAISE EXCEPTION 'open_balances: settle or cancel them before deleting'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF app.owns_active_organization() THEN
                RAISE EXCEPTION 'last_owner: transfer or archive the workspaces first'
                    USING ERRCODE = 'check_violation';
            END IF;
        ELSIF OLD.status = 'deletion_requested' AND NEW.status = 'active' THEN
            IF OLD.deletion_requested_at <= now() - interval '30 days' OR NOT EXISTS (
                SELECT 1 FROM qrza.auth_tokens t
                WHERE t.user_id = OLD.id
                  AND t.purpose = 'deletion_cancellation'
                  AND t.used_at = now()
                  AND t.created_at < now()
            ) THEN
                RAISE EXCEPTION 'a deletion is cancelled only with a ticket, in its 30 days'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
        ELSIF OLD.status = 'deactivated' AND NEW.status = 'active' THEN
            IF NOT EXISTS (
                SELECT 1 FROM qrza.auth_tokens t
                WHERE t.user_id = OLD.id
                  AND t.purpose = 'reactivation'
                  AND t.used_at = now()
                  AND t.created_at < now()
            ) THEN
                RAISE EXCEPTION 'an account is reactivated only with a reactivation ticket'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
        ELSE
            RAISE EXCEPTION 'this status change is not allowed'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    -- When the deletion was requested: the database's, whoever writes the status.
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        NEW.deletion_requested_at := CASE
            WHEN NEW.status = 'deletion_requested' THEN now() END;
    END IF;"""

# As in 0052, for the downgrade.
PREVIOUS_STATUS_RULE = """
    -- The caller's own account only goes active -> deactivated (with no open
    -- balances) or, with a reactivation ticket redeemed in this transaction,
    -- deactivated -> active. Nothing else about status is written by the app (a
    -- write without a user in context is the owner's, not the app's).
    IF NEW.status IS DISTINCT FROM OLD.status AND app.current_user_id() IS NOT NULL THEN
        IF OLD.id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'status changes only for the user in context'
                USING ERRCODE = 'insufficient_privilege';
        ELSIF OLD.status = 'active' AND NEW.status = 'deactivated' THEN
            IF app.user_has_open_balances() THEN
                RAISE EXCEPTION 'open_balances: settle or cancel them before deactivating'
                    USING ERRCODE = 'check_violation';
            END IF;
        ELSIF OLD.status = 'deactivated' AND NEW.status = 'active' THEN
            IF NOT EXISTS (
                SELECT 1 FROM qrza.auth_tokens t
                WHERE t.user_id = OLD.id
                  AND t.purpose = 'reactivation'
                  AND t.used_at = now()
                  AND t.created_at < now()
            ) THEN
                RAISE EXCEPTION 'an account is reactivated only with a reactivation ticket'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
        ELSE
            RAISE EXCEPTION 'this status change is not allowed'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;"""

PURPOSE_CHECK = "auth_tokens_purpose_check"
STAMP_CHECK = "ck_users_deletion_requested_at"


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _update_users(statement: str) -> None:
    """Runs as the table owner: without forced row-level security, because no user
    is in context, and without the guards, whose helper functions it cannot execute."""
    op.execute("ALTER TABLE qrza.users NO FORCE ROW LEVEL SECURITY, DISABLE TRIGGER USER")
    op.execute(statement)
    op.execute("ALTER TABLE qrza.users FORCE ROW LEVEL SECURITY, ENABLE TRIGGER USER")


def upgrade() -> None:
    op.execute("ALTER TABLE qrza.users ADD COLUMN deletion_requested_at timestamptz")
    # Nobody could request a deletion before this, but the status was allowed.
    _update_users(
        "UPDATE qrza.users SET deletion_requested_at = now() WHERE status = 'deletion_requested'"
    )
    op.execute(
        f"ALTER TABLE qrza.users ADD CONSTRAINT {STAMP_CHECK}"
        " CHECK ((status = 'deletion_requested') = (deletion_requested_at IS NOT NULL))"
    )
    op.execute(f"ALTER TABLE qrza.auth_tokens DROP CONSTRAINT {PURPOSE_CHECK}")
    op.execute(
        f"ALTER TABLE qrza.auth_tokens ADD CONSTRAINT {PURPOSE_CHECK} CHECK (purpose IN"
        " ('email_verification', 'password_reset', 'account_link', 'reactivation',"
        " 'deletion_cancellation'))"
    )
    op.execute(ROW_GUARD_TEMPLATE.replace("{cancellation}", CANCELLATION_BRANCH))

    # Same pattern as 0052: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(DEFINER_SQL)
    for fn in DEFINER_FNS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    op.execute(GUARD_USER_TEMPLATE.replace("{status_rule}", STATUS_RULE))


def downgrade() -> None:
    op.execute(GUARD_USER_TEMPLATE.replace("{status_rule}", PREVIOUS_STATUS_RULE))
    op.execute(ROW_GUARD_TEMPLATE.replace("{cancellation}", ""))
    for fn in DEFINER_FNS:
        op.execute(f"DROP FUNCTION {fn}")
    op.execute(f"ALTER TABLE qrza.users DROP CONSTRAINT {STAMP_CHECK}")
    _update_users("UPDATE qrza.users SET status = 'active' WHERE status = 'deletion_requested'")
    # As the table owner, without forced row-level security, as in 0052.
    op.execute("ALTER TABLE qrza.auth_tokens NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM qrza.auth_tokens WHERE purpose = 'deletion_cancellation'")
    op.execute("ALTER TABLE qrza.auth_tokens FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE qrza.auth_tokens DROP CONSTRAINT {PURPOSE_CHECK}")
    op.execute(
        f"ALTER TABLE qrza.auth_tokens ADD CONSTRAINT {PURPOSE_CHECK} CHECK (purpose IN"
        " ('email_verification', 'password_reset', 'account_link', 'reactivation'))"
    )
    op.execute("ALTER TABLE qrza.users DROP COLUMN deletion_requested_at")
