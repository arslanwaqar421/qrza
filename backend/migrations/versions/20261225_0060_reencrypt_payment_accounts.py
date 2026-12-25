"""Move payment account numbers to the current encryption key (#202).

Revision ID: 0060
Revises: 0057
Create Date: 2026-12-25

(0058 and 0059 are taken by work in progress; whichever lands last is re-pointed.)

The worker's ``qrza.reencrypt_payment_accounts`` task, run by hand after a key
rotation, re-encrypts every account sealed with an older key. The keys stay in the
application, so the database only hands out ciphertext and takes ciphertext back.
Accounts of every user are involved, which no RLS policy lets qrza_app reach, so it
goes through three SECURITY DEFINER functions that answer only with no user in
context (the system), never to a request made for someone:

- ``app.payment_account_key_usage()``: how many accounts each key id seals.
- ``app.payment_accounts_to_reseal(key, after, limit)``: the next accounts not sealed
  with ``key``, by id: ids, key id and ciphertext, no title or last digits.
- ``app.reseal_payment_account(...)``: swaps one account's ciphertext and key id, only
  if it is still sealed with the key it was read under, so two runs at once or a
  repeated one never overwrite newer data. Owned by ``qrza_janitor``, which gets
  UPDATE on exactly those three columns; qrza_app still has none.

The swap is not an edit by the owner: the version is not raised, and
``touch_updated_at`` is not fired for qrza_janitor.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0060"
down_revision: str | Sequence[str] | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USAGE_FN = "app.payment_account_key_usage()"
NEXT_FN = "app.payment_accounts_to_reseal(integer, uuid, integer)"
RESEAL_FN = "app.reseal_payment_account(uuid, integer, integer, bytea, bytea)"

USAGE_SQL = """
CREATE FUNCTION app.payment_account_key_usage() RETURNS TABLE (key_id integer, accounts bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT a.key_id::integer, count(*) FROM qrza.payment_accounts a
    WHERE app.current_user_id() IS NULL
    GROUP BY a.key_id ORDER BY a.key_id
$$
"""

NEXT_SQL = """
CREATE FUNCTION app.payment_accounts_to_reseal(p_key integer, p_after uuid, p_limit integer)
RETURNS TABLE (id uuid, user_id uuid, key_id integer, account_number_ct bytea, iban_ct bytea)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT a.id, a.user_id, a.key_id::integer, a.account_number_ct, a.iban_ct
    FROM qrza.payment_accounts a
    WHERE app.current_user_id() IS NULL
      AND a.key_id <> p_key
      AND (p_after IS NULL OR a.id > p_after)
    ORDER BY a.id
    LIMIT least(greatest(p_limit, 0), 1000)
$$
"""

RESEAL_SQL = """
CREATE FUNCTION app.reseal_payment_account(
    p_account uuid, p_from integer, p_to integer, p_number bytea, p_iban bytea
) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF app.current_user_id() IS NOT NULL OR p_from = p_to THEN
        RETURN false;
    END IF;
    UPDATE qrza.payment_accounts
    SET account_number_ct = p_number, iban_ct = p_iban, key_id = p_to
    WHERE id = p_account
      AND key_id = p_from
      AND (iban_ct IS NULL) = (p_iban IS NULL);
    RETURN FOUND;
END $$
"""

SEALED = "key_id, account_number_ct, iban_ct"


def _touch_trigger(*, exempt: bool) -> None:
    when = " WHEN (current_user <> 'qrza_janitor')" if exempt else ""
    op.execute(
        "CREATE OR REPLACE TRIGGER touch_updated_at BEFORE UPDATE ON qrza.payment_accounts"
        f" FOR EACH ROW{when} EXECUTE FUNCTION app.touch_updated_at()"
    )


def upgrade() -> None:
    _touch_trigger(exempt=True)
    op.execute(f"GRANT SELECT (id, user_id, {SEALED}) ON qrza.payment_accounts TO qrza_policy")
    op.execute(f"GRANT SELECT (id, {SEALED}) ON qrza.payment_accounts TO qrza_janitor")
    op.execute(f"GRANT UPDATE ({SEALED}) ON qrza.payment_accounts TO qrza_janitor")
    op.execute("GRANT EXECUTE ON FUNCTION app.current_user_id() TO qrza_janitor")

    # Same pattern as 0046: CREATE on the schema only to take ownership.
    for signature, sql, owner in (
        (USAGE_FN, USAGE_SQL, "qrza_policy"),
        (NEXT_FN, NEXT_SQL, "qrza_policy"),
        (RESEAL_FN, RESEAL_SQL, "qrza_janitor"),
    ):
        op.execute(f"GRANT CREATE ON SCHEMA app TO {owner}")
        op.execute(sql)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO qrza_app")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {owner}")
        op.execute(f"REVOKE CREATE ON SCHEMA app FROM {owner}")


def downgrade() -> None:
    for signature in (RESEAL_FN, NEXT_FN, USAGE_FN):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("REVOKE EXECUTE ON FUNCTION app.current_user_id() FROM qrza_janitor")
    op.execute(f"REVOKE UPDATE ({SEALED}) ON qrza.payment_accounts FROM qrza_janitor")
    op.execute(f"REVOKE SELECT (id, {SEALED}) ON qrza.payment_accounts FROM qrza_janitor")  # noqa: S608
    op.execute(f"REVOKE SELECT (id, user_id, {SEALED}) ON qrza.payment_accounts FROM qrza_policy")  # noqa: S608
    _touch_trigger(exempt=False)
