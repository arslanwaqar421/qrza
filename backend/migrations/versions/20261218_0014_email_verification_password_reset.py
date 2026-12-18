"""Email verification and password reset tokens.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-18

Both flows start with a single-use token sent by mail. The database keeps only its
SHA-256 in ``auth_tokens`` and decides how long it lives:

- ``guard_auth_token_write`` (runs as the caller) makes the expiry, creation time
  and used_at server-owned on insert: 24 hours for an email verification, 30
  minutes for a password reset. No other purpose can be issued. Afterwards a token can only be used once, while it
  is live (used_at set to now()), or have its expiry brought forward (which is how
  issuing a new token retires the earlier ones). Nothing else about it changes.
- ``auth_tokens.email`` records the address a verification token was sent to, so
  it verifies only that address.
- ``app.auth_token_owner`` (read-only, SECURITY DEFINER, owned by qrza_policy)
  answers, before any user is known, which active user a live token of a purpose
  belongs to, and nothing else. Redeeming then runs with that user in context,
  under row-level security: the UPDATE that sets used_at matches only while the
  token is unused and unexpired, and its row lock lets one transaction win.
- ``qrza_app`` may now write ``users.email_verified_at``, but
  ``guard_user_update`` accepts the change only when this transaction redeemed a
  verification token of that user for their current email, issued by an earlier
  transaction, and stamps now(). A verified email stays verified (at its first
  time) whatever is sent. This is defence in depth behind the API, which never
  writes the column otherwise: qrza_app can insert its own user's tokens (own_rows),
  so a token it minted in the same transaction must not count, and the insert
  guard stamps created_at with that transaction's now().

A password reset needs nothing new: with the user in context the app already
replaces the password hash, raises token_version and revokes sessions.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER_FN = "app.auth_token_owner(bytea, text)"
ROW_GUARD_FN = "app.guard_auth_token_write()"

DEFINER_SQL = """
-- The active user a live (unused, unexpired) token of this purpose belongs to.
CREATE FUNCTION app.auth_token_owner(p_token_hash bytea, p_purpose text) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT t.user_id FROM qrza.auth_tokens t
    JOIN qrza.users u ON u.id = t.user_id
    WHERE t.token_hash = p_token_hash
      AND p_purpose IN ('email_verification', 'password_reset')
      AND t.purpose = p_purpose
      AND t.used_at IS NULL
      AND t.expires_at > now()
      AND u.status = 'active'
$$;
"""

ROW_GUARD_SQL = """
CREATE FUNCTION app.guard_auth_token_write() RETURNS trigger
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
END $$;
"""

# 0003's check, plus the rule for email_verified_at.
GUARD_USER_SQL = """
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
        ELSIF NOT EXISTS (
            SELECT 1 FROM qrza.auth_tokens t
            WHERE t.user_id = OLD.id
              AND t.purpose = 'email_verification'
              AND t.used_at = now()
              -- Issued by an earlier transaction: one that mints its own token
              -- and redeems it at once proves nothing.
              AND t.created_at < now()
              AND t.email OPERATOR(public.=) OLD.email
        ) OR NEW.email::text IS DISTINCT FROM OLD.email::text THEN
            RAISE EXCEPTION 'an email is verified only with a verification token'
                USING ERRCODE = 'insufficient_privilege';
        ELSE
            NEW.email_verified_at := now();
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""

# As in 0003, for the downgrade.
PREVIOUS_GUARD_USER_SQL = """
CREATE OR REPLACE FUNCTION app.guard_user_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.token_version < OLD.token_version THEN
        RAISE EXCEPTION 'token_version can only increase'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    op.execute("ALTER TABLE qrza.auth_tokens ADD COLUMN email public.citext")

    _run(ROW_GUARD_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {ROW_GUARD_FN} FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER guard_auth_token_write BEFORE INSERT OR UPDATE ON qrza.auth_tokens"
        f" FOR EACH ROW EXECUTE FUNCTION {ROW_GUARD_FN}"
    )
    _run(GUARD_USER_SQL)

    # Same pattern as 0003 to 0009: qrza_policy needs CREATE on the schema only to
    # take ownership; grants made before the owner change survive it. Reports never
    # redeem a token, so qrza_readonly gets nothing.
    op.execute("GRANT SELECT ON qrza.auth_tokens TO qrza_policy")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    _run(DEFINER_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {OWNER_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {OWNER_FN} TO qrza_app")
    op.execute(f"ALTER FUNCTION {OWNER_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")

    # guard_user_update decides what may be written here.
    op.execute("GRANT UPDATE (email_verified_at) ON qrza.users TO qrza_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (email_verified_at) ON qrza.users FROM qrza_app")
    op.execute(f"DROP FUNCTION {OWNER_FN}")
    op.execute("REVOKE SELECT ON qrza.auth_tokens FROM qrza_policy")
    _run(PREVIOUS_GUARD_USER_SQL)
    op.execute("DROP TRIGGER guard_auth_token_write ON qrza.auth_tokens")
    op.execute(f"DROP FUNCTION {ROW_GUARD_FN}")
    op.execute("ALTER TABLE qrza.auth_tokens DROP COLUMN email")
