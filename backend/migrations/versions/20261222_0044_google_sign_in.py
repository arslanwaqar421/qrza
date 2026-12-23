"""Google sign-in: find an account by its Google subject, and a Google-verified
email at sign-up.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-22

``app.auth_identity_owner`` (read-only, SECURITY DEFINER, owned by qrza_policy)
answers, before any user is known, which user a linked (not unlinked) identity
of a provider and subject belongs to, and nothing else. Signing in then runs
with that user in context, under row-level security.

``guard_user_update`` (0026) gains one more way to verify an email: in the
transaction that created the user, when that transaction also linked an
identity of theirs reporting that same email (the API links it only after
checking Google's signature and ``email_verified`` claim). The database cannot
check a provider's signature, so this rests on the API; it stays narrow: only a
user created in this transaction (``created_at`` is server-owned), never an
existing account, and never another email. Everything else is as in 0026.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0044"
down_revision: str | Sequence[str] | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER_FN = "app.auth_identity_owner(text, text)"

OWNER_SQL = """
CREATE FUNCTION app.auth_identity_owner(p_provider text, p_subject text) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT i.user_id FROM qrza.auth_identities i
    WHERE i.provider = p_provider
      AND i.provider_subject = p_subject
      AND i.unlinked_at IS NULL
$$
"""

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
        ){provider_rule}) OR NEW.email::text IS DISTINCT FROM OLD.email::text THEN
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
    END IF;
    RETURN NEW;
END $$
"""

# Signed up with a provider in this transaction: the user row and an identity
# reporting its email were both written by it.
PROVIDER_RULE = """ OR (
            OLD.created_at = now() AND EXISTS (
                SELECT 1 FROM qrza.auth_identities i
                WHERE i.user_id = OLD.id
                  AND i.linked_at = now()
                  AND i.unlinked_at IS NULL
                  AND i.provider_email OPERATOR(public.=) OLD.email
            )
        )"""

GUARD_USER_SQL = GUARD_USER_TEMPLATE.replace("{provider_rule}", PROVIDER_RULE)
# As in 0026, for the downgrade.
PREVIOUS_GUARD_USER_SQL = GUARD_USER_TEMPLATE.replace("{provider_rule}", "")


def upgrade() -> None:
    op.execute(GUARD_USER_SQL)

    # Same pattern as 0014: qrza_policy needs CREATE on the schema only to take
    # ownership; grants made before the owner change survive it. Reports never
    # sign anyone in, so qrza_readonly gets nothing.
    op.execute("GRANT SELECT ON qrza.auth_identities TO qrza_policy")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(OWNER_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {OWNER_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {OWNER_FN} TO qrza_app")
    op.execute(f"ALTER FUNCTION {OWNER_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {OWNER_FN}")
    op.execute("REVOKE SELECT ON qrza.auth_identities FROM qrza_policy")
    op.execute(PREVIOUS_GUARD_USER_SQL)
