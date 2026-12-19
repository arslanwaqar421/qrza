"""Payment providers and users' payment accounts (DB design 6.1 and 6.2).

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-19

``payment_providers`` is the platform's list of Pakistani banks and wallets,
the same for everyone: the app reads it, nobody writes it but migrations. It is
seeded here; ``iban_bank_code`` is the four letters a PK IBAN carries for that
bank, so an IBAN must match the bank it is entered under.

``payment_accounts`` belong to a user, not a workspace (PRD 10.1). Numbers and
IBANs are stored only as AES-256-GCM ciphertext (the API encrypts them with the
current key of QRZA_PAYMENT_ACCOUNT_KEYS; ``key_id`` names the key, so older keys
keep opening older rows) next to ``last4`` for masked display and
``number_blind_index``, an HMAC under QRZA_PAYMENT_ACCOUNT_INDEX_KEY (which does
not rotate) that finds duplicates without the plaintext. qrza_app may update
only the title, nickname, default and status: a different number is a new account.

Who sees an account (``app.can_view_payment_accounts_of``, running as the
caller): its owner, and, inside the current workspace, someone who owes them on
an open debt or has a payment to them waiting for confirmation; then only active
accounts, and never to a Viewer. Revealing someone else's number writes an audit
event, which qrza_app may insert only for an active account it can see, never as
a Viewer (an external participant of the group, who has no workspace role, may).
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0041"
down_revision: str | Sequence[str] | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCOUNT_NUMBER = "^[0-9]{6,20}$"
MOBILE_NUMBER = "^03[0-9]{9}$"

# (code, name, IBAN bank code) for banks; logos come later with the assets bucket.
BANKS = (
    ("meezan", "Meezan Bank", "MEZN"),
    ("hbl", "HBL", "HABB"),
    ("ubl", "UBL", "UNIL"),
    ("mcb", "MCB Bank", "MUCB"),
    ("abl", "Allied Bank", "ABPA"),
    ("alfalah", "Bank Alfalah", "ALFH"),
    ("bahl", "Bank AL Habib", "BAHL"),
    ("askari", "Askari Bank", "ASCM"),
    ("faysal", "Faysal Bank", "FAYS"),
    ("nbp", "National Bank of Pakistan", "NBPA"),
    ("scb", "Standard Chartered Pakistan", "SCBL"),
    ("js", "JS Bank", "JSBL"),
    ("hmb", "Habib Metropolitan Bank", "MPBL"),
    ("soneri", "Soneri Bank", "SONE"),
    ("bankislami", "BankIslami", "BKIP"),
    ("dib", "Dubai Islamic Bank Pakistan", "DUIB"),
    ("silk", "Silkbank", "SAUD"),
)
WALLETS = (
    ("jazzcash", "JazzCash"),
    ("easypaisa", "Easypaisa"),
    ("sadapay", "SadaPay"),
    ("nayapay", "NayaPay"),
)

TABLES_SQL = """
CREATE TABLE qrza.payment_providers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code text NOT NULL UNIQUE CHECK (code ~ '^[a-z0-9_]{2,40}$'),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
    kind text NOT NULL CHECK (kind IN ('bank', 'wallet')),
    logo_key text CHECK (char_length(logo_key) <= 200),
    account_number_pattern text NOT NULL CHECK (char_length(account_number_pattern) <= 200),
    iban_supported boolean NOT NULL,
    iban_bank_code char(4) CHECK (iban_bank_code ~ '^[A-Z]{4}$'),
    active boolean NOT NULL DEFAULT true,
    sort_order smallint NOT NULL DEFAULT 100,
    CONSTRAINT ck_payment_providers_iban CHECK (iban_supported = (iban_bank_code IS NOT NULL)),
    CONSTRAINT ck_payment_providers_wallet CHECK (kind = 'bank' OR NOT iban_supported)
);

CREATE TABLE qrza.payment_accounts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    provider_id uuid NOT NULL REFERENCES qrza.payment_providers (id),
    account_type text NOT NULL CHECK (account_type IN ('bank_account', 'mobile_wallet')),
    account_title text NOT NULL CHECK (char_length(account_title) BETWEEN 2 AND 100),
    -- 12-byte nonce, ciphertext and 16-byte tag.
    account_number_ct bytea NOT NULL CHECK (octet_length(account_number_ct) BETWEEN 29 AND 200),
    iban_ct bytea CHECK (octet_length(iban_ct) BETWEEN 29 AND 200),
    key_id smallint NOT NULL CHECK (key_id > 0),
    last4 char(4) NOT NULL CHECK (last4 ~ '^[0-9]{4}$'),
    number_blind_index bytea NOT NULL CHECK (octet_length(number_blind_index) = 32),
    nickname text CHECK (char_length(nickname) BETWEEN 1 AND 40),
    is_default boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'deactivated')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    deactivated_at timestamptz,
    CONSTRAINT ck_payment_accounts_default CHECK (NOT is_default OR status = 'active'),
    CONSTRAINT ck_payment_accounts_deactivated
        CHECK ((status = 'deactivated') = (deactivated_at IS NOT NULL))
);
CREATE UNIQUE INDEX uq_payment_accounts_number
    ON qrza.payment_accounts (user_id, provider_id, number_blind_index) WHERE status = 'active';
CREATE UNIQUE INDEX uq_payment_accounts_default
    ON qrza.payment_accounts (user_id) WHERE is_default;
CREATE INDEX ix_payment_accounts_user ON qrza.payment_accounts (user_id, created_at);

CREATE TRIGGER touch_updated_at BEFORE UPDATE ON qrza.payment_accounts
    FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();

-- The account type follows the provider, and a deactivated account stays so.
CREATE FUNCTION app.guard_payment_account() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    v_kind text;
    v_type text;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'deactivated' AND NEW.status = 'active' THEN
            RAISE EXCEPTION 'a deactivated payment account stays deactivated'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    SELECT p.kind INTO v_kind FROM qrza.payment_providers p
    WHERE p.id = NEW.provider_id AND p.active;
    v_type := CASE v_kind WHEN 'bank' THEN 'bank_account' ELSE 'mobile_wallet' END;
    IF v_kind IS NULL OR NEW.account_type <> v_type THEN
        RAISE EXCEPTION 'the account type does not match an active provider'
            USING ERRCODE = 'check_violation';
    END IF;
    IF v_kind = 'wallet' AND NEW.iban_ct IS NOT NULL THEN
        RAISE EXCEPTION 'wallet accounts take no IBAN' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_payment_account BEFORE INSERT OR UPDATE ON qrza.payment_accounts
    FOR EACH ROW EXECUTE FUNCTION app.guard_payment_account();

-- The caller, or, in the current workspace, someone u is owed by (open debt) or
-- who has recorded a payment to u that waits for u. Runs as the caller, so the
-- debts and settlements policies apply as well.
CREATE FUNCTION app.can_view_payment_accounts_of(u uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT u = app.current_user_id()
        OR (app.current_workspace() IS NOT NULL AND app.current_user_id() IS NOT NULL AND (
            EXISTS (SELECT 1 FROM qrza.debts d
                    WHERE d.workspace_id = app.current_workspace()
                      AND d.debtor_user_id = app.current_user_id()
                      AND d.creditor_user_id = u
                      AND d.status IN ('open', 'partially_settled')
                      AND d.outstanding_amount > 0)
            OR EXISTS (SELECT 1 FROM qrza.settlements s
                       WHERE s.workspace_id = app.current_workspace()
                         AND s.payer_user_id = app.current_user_id()
                         AND s.recipient_user_id = u
                         AND s.status = 'pending')))
$$;
"""

POLICIES_SQL = """
CREATE POLICY payment_providers_select ON qrza.payment_providers FOR SELECT
    TO qrza_app, qrza_readonly USING (true);

CREATE POLICY payment_accounts_select ON qrza.payment_accounts FOR SELECT TO qrza_app
    USING (
        user_id = app.current_user_id()
        OR (status = 'active'
            AND NOT app.has_role(ARRAY['viewer'])
            AND app.can_view_payment_accounts_of(user_id))
    );
CREATE POLICY payment_accounts_insert ON qrza.payment_accounts FOR INSERT TO qrza_app
    WITH CHECK (user_id = app.current_user_id());
CREATE POLICY payment_accounts_update ON qrza.payment_accounts FOR UPDATE TO qrza_app
    USING (user_id = app.current_user_id())
    WITH CHECK (user_id = app.current_user_id());
"""

INSERT_POLICY = """
CREATE POLICY audit_events_insert ON qrza.audit_events FOR INSERT TO qrza_app
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND actor_user_id IS NOT DISTINCT FROM app.current_user_id()
        AND (pg_trigger_depth() > 0
             OR (action = 'oversight.read'
                 AND actor_user_id IS NOT NULL
                 AND app.oversight_on()
                 AND app.oversight_allowed()
                 AND app.has_role(ARRAY['owner', 'admin'])){reveal})
    )
"""
REVEAL_CLAUSE = """
             OR (action = 'payment_account.revealed'
                 AND entity_type = 'payment_account'
                 AND group_id IS NULL
                 AND actor_user_id IS NOT NULL
                 AND NOT app.has_role(ARRAY['viewer'])
                 AND EXISTS (SELECT 1 FROM qrza.payment_accounts pa
                             WHERE pa.id = entity_id AND pa.status = 'active'
                               AND pa.user_id <> app.current_user_id()))"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _seed() -> None:
    rows = []
    for order, (code, name, bank_code) in enumerate(BANKS, start=1):
        rows.append(
            f"({_quote(code)}, {_quote(name)}, 'bank', {_quote(ACCOUNT_NUMBER)}, true,"
            f" {_quote(bank_code)}, {order * 10})"
        )
    for order, (code, name) in enumerate(WALLETS, start=1):
        rows.append(
            f"({_quote(code)}, {_quote(name)}, 'wallet', {_quote(MOBILE_NUMBER)}, false,"
            f" NULL, {order * 10})"
        )
    values = ", ".join(rows)  # built from the constants above, quoted
    op.execute(
        "INSERT INTO qrza.payment_providers (code, name, kind, account_number_pattern,"  # noqa: S608
        f" iban_supported, iban_bank_code, sort_order) VALUES {values}"
    )


def upgrade() -> None:
    _run(TABLES_SQL)
    _seed()
    for table in ("payment_providers", "payment_accounts"):
        op.execute(f"ALTER TABLE qrza.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _run(POLICIES_SQL)
    op.execute("REVOKE ALL ON FUNCTION app.guard_payment_account() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION app.can_view_payment_accounts_of(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.can_view_payment_accounts_of(uuid) TO qrza_app")
    op.execute("GRANT SELECT ON qrza.payment_providers TO qrza_app, qrza_readonly")
    op.execute("GRANT SELECT, INSERT ON qrza.payment_accounts TO qrza_app")
    op.execute(
        "GRANT UPDATE (account_title, nickname, is_default, status, version, deactivated_at)"
        " ON qrza.payment_accounts TO qrza_app"
    )
    op.execute("DROP POLICY audit_events_insert ON qrza.audit_events")
    op.execute(INSERT_POLICY.format(reveal=REVEAL_CLAUSE))


def downgrade() -> None:
    op.execute("DROP POLICY audit_events_insert ON qrza.audit_events")
    op.execute(INSERT_POLICY.format(reveal=""))
    op.execute("DROP TABLE qrza.payment_accounts")
    op.execute("DROP TABLE qrza.payment_providers")
    op.execute("DROP FUNCTION app.can_view_payment_accounts_of(uuid)")
    op.execute("DROP FUNCTION app.guard_payment_account()")
