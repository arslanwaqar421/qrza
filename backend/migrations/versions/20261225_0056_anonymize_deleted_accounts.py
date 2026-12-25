"""Anonymise accounts 30 days after their deletion was requested.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-25

**What this erases cannot be restored**, by the downgrade or otherwise. An account
already anonymised stays so after a downgrade.

The worker's ``qrza.anonymize_accounts`` task (beat, hourly, ``scheduled`` queue)
asks ``app.accounts_due_for_deletion`` (read-only, owned by qrza_policy, ids only)
who is due, then calls ``app.anonymize_account`` for each, one transaction each and
with no user or workspace in context.

``app.anonymize_account(uuid)`` is SECURITY DEFINER, owned by ``qrza_janitor`` like
the clean-up functions of 0046. ``qrza_app`` can call it but gets no privilege on any
table. With the user's row locked it checks again that the deletion was requested at
least 30 days ago, so calling it for anyone else does nothing. It answers:
  'not_due'  nothing to erase (any more);
  'held'     an open balance, a pending settlement or an active organization
             workspace they own: nothing is erased, a later pass tries again;
  'erased'   all of it, in this one transaction.
It keeps the user's row and id, as "Deleted user", so expenses, debts, settlements,
comments, memberships and audit events stay as they are. Their sign-ins, tokens,
devices, payment accounts, inbox, preferences and queued deliveries are deleted. The
address on invitations sent to them becomes a placeholder at a reserved domain, and
a pending one expires.

qrza_janitor gets DELETE and column-level SELECT and UPDATE for exactly that. The
guards that keep ``qrza_app`` from rewriting these rows, and the audit and notice
triggers behind them, are not fired for qrza_janitor, which nobody can log in as and
which owns only such functions. ``guard_anonymized`` refuses anyone else a status
change to or from ``anonymized``.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0056"
down_revision: str | Sequence[str] | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DUE_FN = "app.accounts_due_for_deletion(integer)"
ERASE_FN = "app.anonymize_account(uuid)"
FINAL_FN = "app.guard_anonymized()"

DUE_INDEX = "ix_users_deletion_requested_at"

# Accounts held back by a balance come last, so they never crowd out the others.
DUE_SQL = """
CREATE FUNCTION app.accounts_due_for_deletion(p_limit integer) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id FROM qrza.users u
    WHERE u.status = 'deletion_requested'
      AND u.deletion_requested_at <= now() - interval '30 days'
    ORDER BY EXISTS (SELECT 1 FROM qrza.debts d
                     WHERE d.status IN ('open', 'partially_settled')
                       AND u.id IN (d.debtor_user_id, d.creditor_user_id)),
             u.deletion_requested_at
    LIMIT least(greatest(p_limit, 0), 1000)
$$
"""

ERASE_SQL = """
CREATE FUNCTION app.anonymize_account(p_user uuid) RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    address public.citext;
BEGIN
    SELECT u.email INTO address FROM qrza.users u
    WHERE u.id = p_user
      AND u.status = 'deletion_requested'
      AND u.deletion_requested_at <= now() - interval '30 days'
    FOR UPDATE;
    IF NOT FOUND THEN
        RETURN 'not_due';
    END IF;
    IF EXISTS (SELECT 1 FROM qrza.debts d
               WHERE d.status IN ('open', 'partially_settled')
                 AND p_user IN (d.debtor_user_id, d.creditor_user_id))
       OR EXISTS (SELECT 1 FROM qrza.settlements s
                  WHERE s.status = 'pending'
                    AND p_user IN (s.payer_user_id, s.recipient_user_id))
       OR EXISTS (SELECT 1 FROM qrza.workspaces w
                  WHERE w.owner_user_id = p_user
                    AND w.type = 'organization' AND w.status = 'active') THEN
        RETURN 'held';
    END IF;

    DELETE FROM qrza.push_devices WHERE user_id = p_user;
    DELETE FROM qrza.auth_sessions WHERE user_id = p_user;  -- and their refresh tokens
    DELETE FROM qrza.auth_tokens WHERE user_id = p_user;
    DELETE FROM qrza.auth_identities WHERE user_id = p_user;
    DELETE FROM qrza.payment_accounts WHERE user_id = p_user;
    DELETE FROM qrza.outbox_events WHERE user_id = p_user;
    DELETE FROM qrza.notifications WHERE user_id = p_user;
    DELETE FROM qrza.notification_preferences WHERE user_id = p_user;

    IF address IS NOT NULL THEN
        UPDATE qrza.workspace_invitations
        SET email = 'deleted-' || gen_random_uuid() || '@deleted.invalid',
            status = CASE status WHEN 'pending' THEN 'expired' ELSE status END
        WHERE email OPERATOR(public.=) address;
        UPDATE qrza.group_invitations
        SET invitee_email = 'deleted-' || gen_random_uuid() || '@deleted.invalid',
            status = CASE status WHEN 'pending' THEN 'expired' ELSE status END
        WHERE invitee_email OPERATOR(public.=) address;
    END IF;

    UPDATE qrza.users
    SET display_name = 'Deleted user',
        email = NULL,
        email_verified_at = NULL,
        password_hash = NULL,
        phone_e164 = NULL,
        last_active_workspace_id = NULL,
        locale = DEFAULT,
        token_version = token_version + 1,
        status = 'anonymized',
        deletion_requested_at = NULL
    WHERE id = p_user;
    RETURN 'erased';
END $$
"""

FINAL_SQL = """
CREATE FUNCTION app.guard_anonymized() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'an account is anonymized only by its deletion, and for good'
        USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER guard_anonymized BEFORE UPDATE ON qrza.users FOR EACH ROW
    WHEN (current_user <> 'qrza_janitor' AND OLD.status IS DISTINCT FROM NEW.status
          AND 'anonymized' IN (OLD.status, NEW.status))
    EXECUTE FUNCTION app.guard_anonymized();
"""

# What qrza_janitor needs beyond 0046: columns it reads, columns it writes, deletes.
READS = {
    "users": "id, email, status, deletion_requested_at, token_version",
    "debts": "status, debtor_user_id, creditor_user_id",
    "settlements": "status, payer_user_id, recipient_user_id",
    "workspaces": "owner_user_id, type, status",
    "workspace_invitations": "email, status",
    "group_invitations": "invitee_email, status",
    "push_devices": "user_id",
    "auth_sessions": "user_id",
    "auth_tokens": "user_id",
    "auth_identities": "user_id",
    "payment_accounts": "user_id",
    "notification_preferences": "user_id",
    "notifications": "user_id",
    "outbox_events": "user_id",
}
WRITES = {
    "users": (
        "display_name, email, email_verified_at, password_hash, phone_e164,"
        " last_active_workspace_id, locale, token_version, status, deletion_requested_at"
    ),
    "workspace_invitations": "email, status",
    "group_invitations": "invitee_email, status",
}
DELETES = (
    "push_devices",
    "auth_sessions",
    "auth_tokens",
    "auth_identities",
    "payment_accounts",
    "notification_preferences",
)

# (trigger, table, when it fires, its own condition): not fired for qrza_janitor.
EXEMPT_TRIGGERS = (
    ("guard_user_update", "users", "BEFORE UPDATE", None),
    (
        "notify_password_changed",
        "users",
        "AFTER UPDATE OF password_hash",
        "OLD.password_hash IS DISTINCT FROM NEW.password_hash",
    ),
    ("guard_invitation_write", "workspace_invitations", "BEFORE INSERT OR UPDATE", None),
    ("audit_invitation", "workspace_invitations", "AFTER INSERT OR UPDATE OF status", None),
    ("guard_group_invitation_write", "group_invitations", "BEFORE INSERT OR UPDATE", None),
    ("audit_group_invitation", "group_invitations", "AFTER INSERT OR UPDATE OF status", None),
)


def _create_triggers(*, exempt: bool) -> None:
    for name, table, event, condition in EXEMPT_TRIGGERS:
        conditions = [condition] if condition else []
        if exempt:
            conditions.append("current_user <> 'qrza_janitor'")
        when = f" WHEN ({' AND '.join(conditions)})" if conditions else ""
        op.execute(
            f"CREATE OR REPLACE TRIGGER {name} {event} ON qrza.{table}"
            f" FOR EACH ROW{when} EXECUTE FUNCTION app.{name}()"
        )


def upgrade() -> None:
    op.execute(
        f"CREATE INDEX {DUE_INDEX} ON qrza.users (deletion_requested_at)"
        " WHERE deletion_requested_at IS NOT NULL"
    )
    _create_triggers(exempt=True)
    for statement in split_statements(FINAL_SQL):
        op.execute(statement)
    op.execute(f"REVOKE ALL ON FUNCTION {FINAL_FN} FROM PUBLIC")

    for table, columns in READS.items():
        op.execute(f"GRANT SELECT ({columns}) ON qrza.{table} TO qrza_janitor")
    for table, columns in WRITES.items():
        op.execute(f"GRANT UPDATE ({columns}) ON qrza.{table} TO qrza_janitor")
    for table in DELETES:
        op.execute(f"GRANT DELETE ON qrza.{table} TO qrza_janitor")

    # Same pattern as 0046: CREATE on the schema only to take ownership.
    for signature, sql, owner in (
        (DUE_FN, DUE_SQL, "qrza_policy"),
        (ERASE_FN, ERASE_SQL, "qrza_janitor"),
    ):
        op.execute(f"GRANT CREATE ON SCHEMA app TO {owner}")
        op.execute(sql)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO qrza_app")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {owner}")
        op.execute(f"REVOKE CREATE ON SCHEMA app FROM {owner}")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {ERASE_FN}")
    op.execute(f"DROP FUNCTION {DUE_FN}")
    for table in DELETES:
        op.execute(f"REVOKE DELETE ON qrza.{table} FROM qrza_janitor")
    for table, columns in WRITES.items():
        op.execute(f"REVOKE UPDATE ({columns}) ON qrza.{table} FROM qrza_janitor")
    for table, columns in READS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON qrza.{table} FROM qrza_janitor")  # noqa: S608
    op.execute("DROP TRIGGER guard_anonymized ON qrza.users")
    op.execute(f"DROP FUNCTION {FINAL_FN}")
    _create_triggers(exempt=False)
    op.execute(f"DROP INDEX qrza.{DUE_INDEX}")
