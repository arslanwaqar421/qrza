"""The user's own profile: a remembered workspace must be theirs; onboarding is
stamped once; phones are display-only; a password change is notified.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-19

``guard_user_update`` (runs as the caller) gains two rules for PATCH /me, PUT
/me/active-workspace and POST /me/onboarding/complete:

- ``last_active_workspace_id`` may only change to NULL or a workspace the user
  is an active member of, whenever a user is in context (every write by the
  app, since ``users_update`` lets qrza_app change only its user's own row). The foreign key alone would accept any workspace id
  (and its error would tell which ids exist).
- ``onboarding_completed_at`` is server-owned: once set it keeps its first
  value, and setting it stamps now().

Everything else is as in 0014.

Phones: ``users_phone_e164_key`` (unique since 0003) is dropped. Until a phone is
verified by a code sent to it, a number is only what its holder typed: unique,
anyone could take another person's number first, and the refusal would tell
which numbers have accounts. It is shown, never used to sign in or find anyone.

Password change: ``notify_password_changed`` (AFTER UPDATE OF password_hash on
users, as the caller) gives the user a mandatory ``security`` notification in
the same transaction, when the API marked it as a password change
(``qrza.password_change``: not a rehash at sign-in, not a reset) for the user in
context. It writes through ``notifications_insert_security`` (0025).
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0026"
down_revision: str | Sequence[str] | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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
END $$;
"""

# As in 0014, for the downgrade.
PREVIOUS_GUARD_USER_SQL = """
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


NOTIFY_CHANGE_SQL = """
CREATE FUNCTION app.notify_password_changed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF current_setting('qrza.password_change', true) IS DISTINCT FROM 'on'
       OR NEW.id IS DISTINCT FROM app.current_user_id() THEN
        RETURN NULL;
    END IF;
    PERFORM set_config('qrza.password_change', '', true);
    PERFORM set_config('qrza.security_notice_for', NEW.id::text, true);
    INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body)
    VALUES (NEW.id, NULL, 'security', 'Your password was changed',
            'The password of your QRZA account was changed and your other sessions'
            || ' were signed out. If you did not do this, reset your password now.');
    PERFORM set_config('qrza.security_notice_for', '', true);
    RETURN NULL;
END $$;

CREATE TRIGGER notify_password_changed AFTER UPDATE OF password_hash ON qrza.users
    FOR EACH ROW WHEN (OLD.password_hash IS DISTINCT FROM NEW.password_hash)
    EXECUTE FUNCTION app.notify_password_changed();
"""

# A number held by more than one account loses it on the way down (the column
# keeps its unique constraint there). Done as the table owner without forced
# row-level security, which no other role can reach.
RESTORE_PHONE_UNIQUE_SQL = """
ALTER TABLE qrza.users NO FORCE ROW LEVEL SECURITY;
UPDATE qrza.users u SET phone_e164 = NULL
WHERE u.phone_e164 IS NOT NULL
  AND EXISTS (SELECT 1 FROM qrza.users o WHERE o.phone_e164 = u.phone_e164 AND o.id < u.id);
ALTER TABLE qrza.users FORCE ROW LEVEL SECURITY;
ALTER TABLE qrza.users ADD CONSTRAINT users_phone_e164_key UNIQUE (phone_e164);
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    op.execute(GUARD_USER_SQL)
    op.execute("ALTER TABLE qrza.users DROP CONSTRAINT users_phone_e164_key")
    _run(NOTIFY_CHANGE_SQL)
    op.execute("REVOKE ALL ON FUNCTION app.notify_password_changed() FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP TRIGGER notify_password_changed ON qrza.users")
    op.execute("DROP FUNCTION app.notify_password_changed()")
    op.execute(PREVIOUS_GUARD_USER_SQL)
    _run(RESTORE_PHONE_UNIQUE_SQL)
