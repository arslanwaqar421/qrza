"""Account deactivation and self-service reactivation.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-24

A user deactivates their own account (``users.status`` becomes ``deactivated``)
and gets it back by signing in again and confirming with a short-lived ticket.

- ``auth_tokens.purpose`` also accepts ``reactivation``; ``guard_auth_token_write``
  gives it a 10 minute lifetime (server-owned, like the other purposes).
- ``app.user_has_open_balances()`` (read-only, SECURITY DEFINER, owned by
  qrza_policy) answers for ``app.current_user_id()`` only, with a boolean: is the
  user debtor or creditor on an open or partly settled debt, or a party to a
  pending settlement, in any workspace (as a member or an external participant).
  No other workspace's data is exposed.
- ``app.reactivation_ticket_owner`` is like ``app.auth_token_owner`` but for a
  live reactivation ticket of a *deactivated* user (``auth_token_owner`` keeps
  answering for active users only).
- ``qrza_app`` may write ``users.status``, but ``guard_user_update`` accepts only
  two changes, always for the user in context: ``active`` to ``deactivated`` while
  the user has no open balances, and ``deactivated`` to ``active`` in the
  transaction that redeemed a reactivation ticket of that user, issued by an
  earlier transaction. Every other change of status is refused.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0052"
down_revision: str | Sequence[str] | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER_FN = "app.reactivation_ticket_owner(bytea)"
BALANCES_FN = "app.user_has_open_balances()"
ROW_GUARD_FN = "app.guard_auth_token_write()"

DEFINER_SQL = """
-- The deactivated user a live (unused, unexpired) reactivation ticket belongs to.
CREATE FUNCTION app.reactivation_ticket_owner(p_token_hash bytea) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT t.user_id FROM qrza.auth_tokens t
    JOIN qrza.users u ON u.id = t.user_id
    WHERE t.token_hash = p_token_hash
      AND t.purpose = 'reactivation'
      AND t.used_at IS NULL
      AND t.expires_at > now()
      AND u.status = 'deactivated'
$$;

-- Does the context user owe or is owed on an open debt, or take part in a pending
-- settlement, anywhere? A boolean about the caller only.
CREATE FUNCTION app.user_has_open_balances() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT app.current_user_id() IS NOT NULL AND (
        EXISTS (
            SELECT 1 FROM qrza.debts d
            WHERE d.status IN ('open', 'partially_settled')
              AND app.current_user_id() IN (d.debtor_user_id, d.creditor_user_id)
        )
        OR EXISTS (
            SELECT 1 FROM qrza.settlements s
            WHERE s.status = 'pending'
              AND app.current_user_id() IN (s.payer_user_id, s.recipient_user_id)
        )
    )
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
            NEW.expires_at := now() + interval '30 minutes';{reactivation}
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

REACTIVATION_BRANCH = """
        ELSIF NEW.purpose = 'reactivation' THEN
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


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    op.execute(f"ALTER TABLE qrza.auth_tokens DROP CONSTRAINT {PURPOSE_CHECK}")
    op.execute(
        f"ALTER TABLE qrza.auth_tokens ADD CONSTRAINT {PURPOSE_CHECK} CHECK (purpose IN"
        " ('email_verification', 'password_reset', 'account_link', 'reactivation'))"
    )
    op.execute(ROW_GUARD_TEMPLATE.replace("{reactivation}", REACTIVATION_BRANCH))
    op.execute(GUARD_USER_TEMPLATE.replace("{status_rule}", STATUS_RULE))

    # Same pattern as 0014 and 0044: qrza_policy needs CREATE on the schema only
    # to take ownership; grants made before the owner change survive it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(DEFINER_SQL)
    for fn in (OWNER_FN, BALANCES_FN):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app")
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    # guard_user_update decides what may be written here.
    op.execute("GRANT UPDATE (status) ON qrza.users TO qrza_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (status) ON qrza.users FROM qrza_app")
    op.execute(GUARD_USER_TEMPLATE.replace("{status_rule}", ""))
    op.execute(ROW_GUARD_TEMPLATE.replace("{reactivation}", ""))
    op.execute(f"DROP FUNCTION {OWNER_FN}")
    op.execute(f"DROP FUNCTION {BALANCES_FN}")
    # As the table owner, without forced row-level security (which no other role can
    # reach), as in 0026: no user is in context here to see the rows.
    op.execute("ALTER TABLE qrza.auth_tokens NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM qrza.auth_tokens WHERE purpose = 'reactivation'")
    op.execute("ALTER TABLE qrza.auth_tokens FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE qrza.auth_tokens DROP CONSTRAINT {PURPOSE_CHECK}")
    op.execute(
        f"ALTER TABLE qrza.auth_tokens ADD CONSTRAINT {PURPOSE_CHECK} CHECK (purpose IN"
        " ('email_verification', 'password_reset', 'account_link'))"
    )
