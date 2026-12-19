"""The user's own profile: a remembered workspace must be theirs; onboarding is stamped once.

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
"""

from collections.abc import Sequence

from alembic import op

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


def upgrade() -> None:
    op.execute(GUARD_USER_SQL)


def downgrade() -> None:
    op.execute(PREVIOUS_GUARD_USER_SQL)
