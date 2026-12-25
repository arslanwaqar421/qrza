"""Nobody gets a new debt with a person whose account is being deleted.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-25

- ``app.user_is_deactivated`` (and ``app.email_is_deactivated``, which asks it) also
  answers true for ``deletion_requested`` and ``anonymized``, with the same limits on
  who may ask as in 0053. Other members see one flag and cannot tell which it is.
- ``refuse_leaving_people`` on ``debts`` and ``settlements`` refuses a new row whose
  parties include someone ``deletion_requested`` or ``anonymized``. It closes what the
  API's own check leaves open on purpose: editing an expense that already includes
  the person. A ``deactivated`` person can still be on such an edit, as before. The
  trigger function is SECURITY DEFINER because the writer may not read anyone's
  status; it raises, or says nothing. Its name sorts after the ``guard_*`` triggers,
  so whoever may not write here at all is told that first.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0055"
down_revision: str | Sequence[str] | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FLAG_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.user_is_deactivated(p_user uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT COALESCE(
        (SELECT {answer} FROM qrza.users u
         WHERE u.id = p_user
           AND (
               u.id = app.current_user_id()
               OR EXISTS (SELECT 1 FROM qrza.workspace_members m
                          WHERE m.workspace_id = app.current_workspace() AND m.user_id = u.id)
               OR EXISTS (SELECT 1 FROM qrza.group_participants p
                          WHERE p.workspace_id = app.current_workspace() AND p.user_id = u.id)
           )),
        false)
$$
"""

REFUSE_FN = "app.refuse_leaving_people()"
REFUSE_SQL = """
CREATE FUNCTION app.refuse_leaving_people() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    parties uuid[];
BEGIN
    IF TG_TABLE_NAME = 'debts' THEN
        parties := ARRAY[NEW.debtor_user_id, NEW.creditor_user_id];
    ELSE
        parties := ARRAY[NEW.payer_user_id, NEW.recipient_user_id];
    END IF;
    IF EXISTS (SELECT 1 FROM qrza.users u
               WHERE u.id = ANY (parties)
                 AND u.status IN ('deletion_requested', 'anonymized')) THEN
        RAISE EXCEPTION 'user_deactivated: someone on it no longer uses QRZA'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""


def _replace_flag(answer: str) -> None:
    # Owned by qrza_policy since 0053: only its owner may replace it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute(FLAG_TEMPLATE.replace("{answer}", answer))
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def upgrade() -> None:
    _replace_flag("u.status <> 'active'")
    op.execute(REFUSE_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {REFUSE_FN} FROM PUBLIC")
    for table in ("debts", "settlements"):
        op.execute(
            f"CREATE TRIGGER refuse_leaving_people BEFORE INSERT ON qrza.{table}"
            f" FOR EACH ROW EXECUTE FUNCTION {REFUSE_FN}"
        )
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(f"ALTER FUNCTION {REFUSE_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def downgrade() -> None:
    for table in ("settlements", "debts"):
        op.execute(f"DROP TRIGGER refuse_leaving_people ON qrza.{table}")
    op.execute(f"DROP FUNCTION {REFUSE_FN}")
    _replace_flag("u.status = 'deactivated'")
