"""Expenses, revisions, debts, the debt ledger and settlements with forced RLS.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-18

Database Design Document sections 5 and 7. The ledger invariants are enforced
here, not only in the service layer:

- L1, L2, L3: a deferred check per expense, at commit, against its current
  revision: payers and splits add up to the amount, the expense mirrors the
  revision, and the live (not superseded) debts all belong to that revision and
  match each person's paid minus share, running from people who owe to people
  who are owed. Everyone on an expense is an active participant of its group.
- Edits, corrections and reversals: a new revision supersedes every debt of the
  expense through an adjustment and writes new debts (none for a reversal). It
  is refused while any debt has a completed or pending settlement or was written
  off; editing a partly settled expense comes later.
- L4, L5: a debt's outstanding and current amounts are always recomputed from
  its ledger entries; nothing else can set them.
- L6: revisions, payers, splits, ledger entries, adjustments and settlement
  history are insert-only for the app and refuse UPDATE, DELETE and TRUNCATE.
- L7: ledger entries and settlements for one debt are serialised and can never
  take the outstanding amount (less pending settlements) below zero.
- L8: composite tenant keys tie every row of a chain to one workspace and group.
- L9: the expense currency is the workspace's base currency, which cannot change
  once the workspace has an expense.

Validation that must read rows the caller cannot see runs in trigger functions
owned by qrza_policy (read-only). They answer 'not found' for anything outside
the caller's workspace and groups before giving a detailed error, and no error
names an amount. Ledger writes run at read committed, so the rows read after
each advisory lock are current. Writes made on the caller's behalf (the
origination entry, the settlement entry, settlement history, the debt
recompute) run as the caller, so RLS still applies to them.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "expenses",
    "expense_revisions",
    "expense_payers",
    "expense_splits",
    "expense_adjustments",
    "debts",
    "settlements",
    "debt_ledger_entries",
    "settlement_status_history",
)
APPEND_ONLY = (
    "expense_revisions",
    "expense_payers",
    "expense_splits",
    "expense_adjustments",
    "debt_ledger_entries",
    "settlement_status_history",
)
MUTABLE = ("expenses", "debts", "settlements")

TABLES_SQL = """
CREATE TABLE qrza.expenses (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    group_id uuid NOT NULL,
    current_revision_no integer NOT NULL DEFAULT 1 CHECK (current_revision_no > 0),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    amount numeric(18, 2) NOT NULL CHECK (amount >= 0),
    currency char(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    category_id uuid NOT NULL REFERENCES qrza.categories (id),
    expense_date date NOT NULL,
    split_method text NOT NULL
        CHECK (split_method IN ('equal', 'exact', 'percentage', 'shares')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'reversed')),
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    idempotency_key text CHECK (idempotency_key ~ '^[A-Za-z0-9_-]{16,128}$'),
    request_hash bytea CHECK (octet_length(request_hash) = 32),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_expenses_workspace_id_id UNIQUE (workspace_id, id),
    CONSTRAINT uq_expenses_idempotency UNIQUE (workspace_id, created_by, idempotency_key),
    CONSTRAINT ck_expenses_idempotency CHECK ((idempotency_key IS NULL) = (request_hash IS NULL)),
    CONSTRAINT uq_expenses_workspace_group_id UNIQUE (workspace_id, group_id, id),
    CONSTRAINT fk_expenses_group FOREIGN KEY (workspace_id, group_id)
        REFERENCES qrza.groups (workspace_id, id),
    CONSTRAINT ck_expenses_amount CHECK (amount > 0 OR status = 'reversed')
);
CREATE INDEX ix_expenses_group_date ON qrza.expenses (workspace_id, group_id, expense_date DESC);

CREATE TABLE qrza.expense_revisions (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    expense_id uuid NOT NULL,
    revision_no integer NOT NULL CHECK (revision_no > 0),
    kind text NOT NULL CHECK (kind IN ('original', 'edit', 'correction', 'reversal')),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    description text CHECK (char_length(description) <= 1000),
    amount numeric(18, 2) NOT NULL CHECK (amount >= 0),
    currency char(3) NOT NULL,
    category_id uuid NOT NULL REFERENCES qrza.categories (id),
    expense_date date NOT NULL,
    split_method text NOT NULL
        CHECK (split_method IN ('equal', 'exact', 'percentage', 'shares')),
    reason text CHECK (char_length(reason) <= 500),
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_expense_revisions_workspace_id_id UNIQUE (workspace_id, id),
    CONSTRAINT uq_expense_revisions_number UNIQUE (expense_id, revision_no),
    CONSTRAINT fk_expense_revisions_expense FOREIGN KEY (workspace_id, expense_id)
        REFERENCES qrza.expenses (workspace_id, id),
    CONSTRAINT ck_expense_revisions_amount
        CHECK ((kind = 'reversal') = (amount = 0)),
    CONSTRAINT ck_expense_revisions_first CHECK ((revision_no = 1) = (kind = 'original')),
    CONSTRAINT ck_expense_revisions_reason
        CHECK (kind NOT IN ('correction', 'reversal') OR reason IS NOT NULL)
);

CREATE TABLE qrza.expense_payers (
    workspace_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    amount numeric(18, 2) NOT NULL CHECK (amount > 0),
    PRIMARY KEY (revision_id, user_id),
    CONSTRAINT fk_expense_payers_revision FOREIGN KEY (workspace_id, revision_id)
        REFERENCES qrza.expense_revisions (workspace_id, id)
);

CREATE TABLE qrza.expense_splits (
    workspace_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES qrza.users (id),
    position smallint NOT NULL CHECK (position >= 0),
    input_exact numeric(18, 2) CHECK (input_exact >= 0),
    input_percent numeric(7, 4) CHECK (input_percent > 0 AND input_percent <= 100),
    input_shares numeric(12, 4) CHECK (input_shares > 0),
    share_amount numeric(18, 2) NOT NULL CHECK (share_amount >= 0),
    PRIMARY KEY (revision_id, user_id),
    CONSTRAINT uq_expense_splits_position UNIQUE (revision_id, position),
    CONSTRAINT fk_expense_splits_revision FOREIGN KEY (workspace_id, revision_id)
        REFERENCES qrza.expense_revisions (workspace_id, id)
);

CREATE TABLE qrza.expense_adjustments (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    expense_id uuid NOT NULL,
    from_revision_id uuid NOT NULL,
    to_revision_id uuid NOT NULL UNIQUE,
    kind text NOT NULL CHECK (kind IN ('edit', 'correction', 'reversal')),
    reason text CHECK (char_length(reason) <= 500),
    created_by uuid NOT NULL REFERENCES qrza.users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_expense_adjustments_workspace_id_id UNIQUE (workspace_id, id),
    CONSTRAINT fk_expense_adjustments_expense FOREIGN KEY (workspace_id, expense_id)
        REFERENCES qrza.expenses (workspace_id, id),
    CONSTRAINT fk_expense_adjustments_from FOREIGN KEY (workspace_id, from_revision_id)
        REFERENCES qrza.expense_revisions (workspace_id, id),
    CONSTRAINT fk_expense_adjustments_to FOREIGN KEY (workspace_id, to_revision_id)
        REFERENCES qrza.expense_revisions (workspace_id, id)
);

CREATE TABLE qrza.debts (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    group_id uuid NOT NULL,
    expense_id uuid NOT NULL,
    origin_revision_id uuid NOT NULL,
    debtor_user_id uuid NOT NULL REFERENCES qrza.users (id),
    creditor_user_id uuid NOT NULL REFERENCES qrza.users (id),
    currency char(3) NOT NULL,
    original_amount numeric(18, 2) NOT NULL CHECK (original_amount > 0),
    current_amount numeric(18, 2) NOT NULL CHECK (current_amount >= 0),
    outstanding_amount numeric(18, 2) NOT NULL CHECK (outstanding_amount >= 0),
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'partially_settled', 'settled', 'superseded', 'written_off')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    settled_at timestamptz,
    CONSTRAINT uq_debts_workspace_id_id UNIQUE (workspace_id, id),
    CONSTRAINT uq_debts_workspace_group_id UNIQUE (workspace_id, group_id, id),
    CONSTRAINT fk_debts_expense FOREIGN KEY (workspace_id, group_id, expense_id)
        REFERENCES qrza.expenses (workspace_id, group_id, id),
    CONSTRAINT fk_debts_revision FOREIGN KEY (workspace_id, origin_revision_id)
        REFERENCES qrza.expense_revisions (workspace_id, id),
    CONSTRAINT ck_debts_parties CHECK (debtor_user_id <> creditor_user_id),
    CONSTRAINT ck_debts_outstanding CHECK (outstanding_amount <= current_amount)
);
CREATE UNIQUE INDEX uq_debts_revision_pair ON qrza.debts
    (origin_revision_id, debtor_user_id, creditor_user_id);
CREATE INDEX ix_debts_group_debtor ON qrza.debts (workspace_id, group_id, debtor_user_id)
    WHERE status IN ('open', 'partially_settled');
CREATE INDEX ix_debts_group_creditor ON qrza.debts (workspace_id, group_id, creditor_user_id)
    WHERE status IN ('open', 'partially_settled');
CREATE INDEX ix_debts_expense ON qrza.debts (expense_id);

CREATE TABLE qrza.settlements (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    group_id uuid NOT NULL,
    debt_id uuid NOT NULL,
    payer_user_id uuid NOT NULL REFERENCES qrza.users (id),
    recipient_user_id uuid NOT NULL REFERENCES qrza.users (id),
    recorded_by uuid NOT NULL REFERENCES qrza.users (id),
    amount numeric(18, 2) NOT NULL CHECK (amount > 0),
    currency char(3) NOT NULL,
    method text NOT NULL CHECK (method IN (
        'bank_transfer', 'jazzcash', 'easypaisa', 'sadapay', 'nayapay', 'cash', 'other'
    )),
    note text CHECK (char_length(note) <= 500),
    policy_applied text NOT NULL
        CHECK (policy_applied IN ('automatic', 'recipient_confirmation')),
    status text NOT NULL CHECK (status IN ('pending', 'completed', 'rejected', 'cancelled')),
    idempotency_key text NOT NULL CHECK (char_length(idempotency_key) BETWEEN 1 AND 200),
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    responded_by uuid REFERENCES qrza.users (id),
    responded_at timestamptz,
    response_note text CHECK (char_length(response_note) <= 500),
    CONSTRAINT uq_settlements_workspace_id_id UNIQUE (workspace_id, id),
    CONSTRAINT uq_settlements_idempotency UNIQUE (recorded_by, idempotency_key),
    CONSTRAINT fk_settlements_debt FOREIGN KEY (workspace_id, group_id, debt_id)
        REFERENCES qrza.debts (workspace_id, group_id, id),
    CONSTRAINT ck_settlements_recorder
        CHECK (recorded_by IN (payer_user_id, recipient_user_id)),
    CONSTRAINT ck_settlements_completed
        CHECK ((status = 'completed') = (completed_at IS NOT NULL))
);
CREATE INDEX ix_settlements_debt ON qrza.settlements (debt_id, status);
CREATE INDEX ix_settlements_group ON qrza.settlements (workspace_id, group_id, created_at DESC);

CREATE TABLE qrza.debt_ledger_entries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    debt_id uuid NOT NULL,
    entry_type text NOT NULL
        CHECK (entry_type IN ('origination', 'settlement', 'supersede', 'write_off')),
    amount numeric(18, 2) NOT NULL,
    outstanding_after numeric(18, 2) NOT NULL CHECK (outstanding_after >= 0),
    settlement_id uuid,
    expense_adjustment_id uuid,
    actor_user_id uuid NOT NULL REFERENCES qrza.users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_debt_ledger_entries_debt FOREIGN KEY (workspace_id, debt_id)
        REFERENCES qrza.debts (workspace_id, id),
    CONSTRAINT fk_debt_ledger_entries_settlement FOREIGN KEY (workspace_id, settlement_id)
        REFERENCES qrza.settlements (workspace_id, id),
    CONSTRAINT fk_debt_ledger_entries_adjustment FOREIGN KEY (workspace_id, expense_adjustment_id)
        REFERENCES qrza.expense_adjustments (workspace_id, id),
    CONSTRAINT ck_debt_ledger_entries_sign
        CHECK ((entry_type = 'origination') = (amount > 0) AND amount <> 0),
    CONSTRAINT ck_debt_ledger_entries_settlement
        CHECK ((entry_type = 'settlement') = (settlement_id IS NOT NULL)),
    CONSTRAINT ck_debt_ledger_entries_adjustment
        CHECK ((entry_type = 'supersede') = (expense_adjustment_id IS NOT NULL))
);
CREATE UNIQUE INDEX uq_debt_ledger_entries_settlement ON qrza.debt_ledger_entries (settlement_id)
    WHERE settlement_id IS NOT NULL;
CREATE UNIQUE INDEX uq_debt_ledger_entries_origination ON qrza.debt_ledger_entries (debt_id)
    WHERE entry_type = 'origination';
CREATE INDEX ix_debt_ledger_entries_debt ON qrza.debt_ledger_entries (debt_id, created_at);

CREATE TABLE qrza.settlement_status_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    settlement_id uuid NOT NULL,
    from_status text,
    to_status text NOT NULL,
    actor_user_id uuid NOT NULL REFERENCES qrza.users (id),
    note text CHECK (char_length(note) <= 500),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_settlement_status_history_settlement FOREIGN KEY (workspace_id, settlement_id)
        REFERENCES qrza.settlements (workspace_id, id)
);
CREATE INDEX ix_settlement_status_history_settlement
    ON qrza.settlement_status_history (settlement_id, created_at);
"""

# Functions owned by qrza_policy (read-only). Trigger functions cannot be called
# directly, and the two plain helpers are granted to no one, so running them with
# RLS bypassed leaks nothing to callers. Every guard first checks that the row's
# parents are in the caller's workspace and group, and answers 'not found' (the
# same SQLSTATE whatever the reason) before any detailed error.
DEFINER_SQL = """
-- The checks that follow a lock read fresh rows only at read committed.
CREATE FUNCTION app.ledger_lock(key text) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'ledger writes need read committed isolation'
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(key, 0));
END $$;

-- The same key, held shared: shared holders run together and only wait for
-- (and hold off) an exclusive ledger_lock on that key.
CREATE FUNCTION app.ledger_lock_shared(key text) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'ledger writes need read committed isolation'
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(key, 0));
END $$;

CREATE FUNCTION app.is_active_participant(g uuid, who uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM qrza.group_participants p
        WHERE p.group_id = g AND p.user_id = who AND p.status = 'active'
          AND (p.participant_type = 'external' OR EXISTS (
              SELECT 1 FROM qrza.workspace_members m
              WHERE m.workspace_id = p.workspace_id AND m.user_id = who AND m.status = 'active'
          ))
    )
$$;

CREATE FUNCTION app.guard_expense_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    base char(3);
    rev qrza.expense_revisions%ROWTYPE;
BEGIN
    IF NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR NOT app.can_access_group(NEW.group_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT app.group_is_writable(NEW.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        -- L9: serialised with guard_workspace_currency, which takes this key
        -- exclusively; expenses posted in one workspace don't wait for each other.
        PERFORM app.ledger_lock_shared('workspace-currency:' || NEW.workspace_id::text);
        SELECT w.base_currency INTO base FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
        IF NEW.currency IS DISTINCT FROM base THEN
            RAISE EXCEPTION 'expense currency must be the workspace currency'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM qrza.categories c
            WHERE c.id = NEW.category_id AND c.status = 'active'
              AND (c.workspace_id IS NULL OR c.workspace_id = NEW.workspace_id)
        ) THEN
            RAISE EXCEPTION 'unknown category' USING ERRCODE = 'foreign_key_violation';
        END IF;
        NEW.current_revision_no := 1;
        NEW.status := 'active';
        NEW.version := 1;
        NEW.created_at := now();
        NEW.updated_at := now();
        RETURN NEW;
    END IF;

    IF (NEW.id, NEW.workspace_id, NEW.group_id, NEW.currency, NEW.created_by, NEW.created_at,
        NEW.idempotency_key, NEW.request_hash)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.group_id, OLD.currency, OLD.created_by, OLD.created_at,
        OLD.idempotency_key, OLD.request_hash) THEN
        RAISE EXCEPTION 'expense identity cannot be changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'reversed' THEN
        RAISE EXCEPTION 'a reversed expense cannot change' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.current_revision_no = OLD.current_revision_no THEN
        -- Only a new revision changes what an expense says.
        IF (NEW.title, NEW.amount, NEW.category_id, NEW.expense_date, NEW.split_method, NEW.status)
           IS DISTINCT FROM
           (OLD.title, OLD.amount, OLD.category_id, OLD.expense_date, OLD.split_method, OLD.status)
        THEN
            RAISE EXCEPTION 'expenses change only through a new revision'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        IF NEW.current_revision_no <> OLD.current_revision_no + 1 THEN
            RAISE EXCEPTION 'revisions advance one at a time' USING ERRCODE = 'check_violation';
        END IF;
        SELECT * INTO rev FROM qrza.expense_revisions r
        WHERE r.expense_id = OLD.id AND r.revision_no = NEW.current_revision_no;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'the new revision does not exist'
                USING ERRCODE = 'foreign_key_violation';
        END IF;
        NEW.title := rev.title;
        NEW.amount := rev.amount;
        NEW.category_id := rev.category_id;
        NEW.expense_date := rev.expense_date;
        NEW.split_method := rev.split_method;
        NEW.status := CASE WHEN rev.kind = 'reversal' THEN 'reversed' ELSE 'active' END;
    END IF;
    NEW.version := OLD.version + 1;
    NEW.updated_at := now();
    RETURN NEW;
END $$;

CREATE FUNCTION app.guard_revision_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    exp qrza.expenses%ROWTYPE;
    lock_id uuid;
BEGIN
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = NEW.expense_id;
    IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR exp.workspace_id <> NEW.workspace_id OR NOT app.can_access_group(exp.group_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT app.group_is_writable(exp.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF exp.status = 'reversed' THEN
        RAISE EXCEPTION 'a reversed expense cannot change' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revision_no = 1 THEN
        IF EXISTS (SELECT 1 FROM qrza.expense_revisions r WHERE r.expense_id = exp.id) THEN
            RAISE EXCEPTION 'the expense already has revision 1' USING ERRCODE = 'unique_violation';
        END IF;
    ELSIF NEW.revision_no <> exp.current_revision_no + 1 THEN
        RAISE EXCEPTION 'revisions advance one at a time' USING ERRCODE = 'check_violation';
    ELSE
        -- A new revision supersedes every debt of the expense, so no money may
        -- have moved against any of them (partly settled edits come later).
        FOR lock_id IN
            SELECT d.id FROM qrza.debts d WHERE d.expense_id = exp.id ORDER BY d.id
        LOOP
            PERFORM app.ledger_lock('qrza.debt:' || lock_id::text);
        END LOOP;
        IF EXISTS (
            SELECT 1 FROM qrza.debts d
            WHERE d.expense_id = exp.id AND (d.status = 'written_off' OR EXISTS (
                SELECT 1 FROM qrza.settlements s
                WHERE s.debt_id = d.id AND s.status IN ('completed', 'pending')
            ))
        ) THEN
            RAISE EXCEPTION 'settlements_exist' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.currency IS DISTINCT FROM exp.currency THEN
        RAISE EXCEPTION 'a revision keeps the expense currency' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM qrza.categories c
        WHERE c.id = NEW.category_id AND c.status = 'active'
          AND (c.workspace_id IS NULL OR c.workspace_id = NEW.workspace_id)
    ) THEN
        RAISE EXCEPTION 'unknown category' USING ERRCODE = 'foreign_key_violation';
    END IF;
    NEW.created_at := now();
    RETURN NEW;
END $$;

-- Payers and splits: written with their revision, for people in the group.
CREATE FUNCTION app.guard_revision_part() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    rev qrza.expense_revisions%ROWTYPE;
    exp qrza.expenses%ROWTYPE;
BEGIN
    SELECT * INTO rev FROM qrza.expense_revisions r WHERE r.id = NEW.revision_id;
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = rev.expense_id;
    IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR rev.workspace_id <> NEW.workspace_id OR NOT app.can_access_group(exp.group_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF rev.created_at <> now() THEN
        RAISE EXCEPTION 'payers and splits are written with their revision'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT app.is_active_participant(exp.group_id, NEW.user_id) THEN
        RAISE EXCEPTION 'everyone on an expense must be in its group'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION app.guard_adjustment_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    exp qrza.expenses%ROWTYPE;
    from_rev qrza.expense_revisions%ROWTYPE;
    to_rev qrza.expense_revisions%ROWTYPE;
BEGIN
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = NEW.expense_id;
    SELECT * INTO from_rev FROM qrza.expense_revisions r WHERE r.id = NEW.from_revision_id;
    SELECT * INTO to_rev FROM qrza.expense_revisions r WHERE r.id = NEW.to_revision_id;
    IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR exp.workspace_id <> NEW.workspace_id OR NOT app.can_access_group(exp.group_id)
       OR from_rev.expense_id IS DISTINCT FROM exp.id
       OR to_rev.expense_id IS DISTINCT FROM exp.id THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF to_rev.revision_no <> from_rev.revision_no + 1 OR to_rev.kind <> NEW.kind THEN
        RAISE EXCEPTION 'the adjustment does not match its revisions'
            USING ERRCODE = 'check_violation';
    END IF;
    NEW.created_at := now();
    RETURN NEW;
END $$;

-- L4 and L5: a debt's amounts and status always follow its ledger.
CREATE FUNCTION app.guard_debt_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    rev qrza.expense_revisions%ROWTYPE;
    exp qrza.expenses%ROWTYPE;
    total numeric(18, 2);
    originated boolean;
    superseded boolean;
    written_off boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT * INTO exp FROM qrza.expenses e WHERE e.id = NEW.expense_id;
        SELECT * INTO rev FROM qrza.expense_revisions r WHERE r.id = NEW.origin_revision_id;
        IF exp.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
           OR exp.workspace_id <> NEW.workspace_id OR exp.group_id <> NEW.group_id
           OR NOT app.can_access_group(exp.group_id)
           OR rev.expense_id IS DISTINCT FROM exp.id THEN
            RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
        END IF;
        IF NOT app.group_is_writable(NEW.group_id) THEN
            RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
        END IF;
        IF rev.created_at <> now() THEN
            RAISE EXCEPTION 'debts are written with their revision'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.currency IS DISTINCT FROM exp.currency THEN
            RAISE EXCEPTION 'a debt keeps the expense currency' USING ERRCODE = 'check_violation';
        END IF;
        IF NOT app.is_active_participant(exp.group_id, NEW.debtor_user_id)
           OR NOT app.is_active_participant(exp.group_id, NEW.creditor_user_id) THEN
            RAISE EXCEPTION 'everyone on an expense must be in its group'
                USING ERRCODE = 'check_violation';
        END IF;
        NEW.current_amount := NEW.original_amount;
        NEW.outstanding_amount := 0;
        NEW.status := 'open';
        NEW.settled_at := NULL;
        NEW.created_at := now();
        NEW.updated_at := now();
        RETURN NEW;
    END IF;

    -- Only the ledger recompute below reaches here (see the debts_update policy).
    IF NEW.workspace_id IS DISTINCT FROM app.current_workspace() THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF (NEW.id, NEW.workspace_id, NEW.group_id, NEW.expense_id, NEW.origin_revision_id,
        NEW.debtor_user_id, NEW.creditor_user_id, NEW.currency, NEW.original_amount,
        NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.group_id, OLD.expense_id, OLD.origin_revision_id,
        OLD.debtor_user_id, OLD.creditor_user_id, OLD.currency, OLD.original_amount,
        OLD.created_at) THEN
        RAISE EXCEPTION 'debt identity cannot be changed' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT coalesce(sum(l.amount), 0),
           bool_or(l.entry_type = 'origination'),
           bool_or(l.entry_type = 'supersede'),
           bool_or(l.entry_type = 'write_off')
      INTO total, originated, superseded, written_off
      FROM qrza.debt_ledger_entries l WHERE l.debt_id = OLD.id;
    NEW.outstanding_amount := total;
    NEW.current_amount := OLD.original_amount;
    NEW.status := CASE
        WHEN superseded THEN 'superseded'
        WHEN written_off THEN 'written_off'
        WHEN coalesce(originated, false) AND total = 0 THEN 'settled'
        WHEN total < NEW.current_amount THEN 'partially_settled'
        ELSE 'open' END;
    NEW.settled_at := CASE WHEN NEW.status = 'settled'
                           THEN coalesce(OLD.settled_at, now()) END;
    NEW.updated_at := now();
    RETURN NEW;
END $$;

-- L7: entries for one debt are serialised and never take it below zero.
CREATE FUNCTION app.guard_ledger_entry() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    debt qrza.debts%ROWTYPE;
    settlement qrza.settlements%ROWTYPE;
    adjustment qrza.expense_adjustments%ROWTYPE;
    outstanding numeric(18, 2);
    me uuid := app.current_user_id();
BEGIN
    PERFORM app.ledger_lock('qrza.debt:' || NEW.debt_id::text);
    SELECT * INTO debt FROM qrza.debts d WHERE d.id = NEW.debt_id;
    SELECT * INTO settlement FROM qrza.settlements s WHERE s.id = NEW.settlement_id;
    SELECT * INTO adjustment FROM qrza.expense_adjustments a
    WHERE a.id = NEW.expense_adjustment_id;
    IF debt.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR debt.workspace_id <> NEW.workspace_id
       OR NOT (app.can_access_group(debt.group_id)
               OR me IN (debt.debtor_user_id, debt.creditor_user_id))
       OR (NEW.settlement_id IS NOT NULL AND settlement.debt_id IS DISTINCT FROM debt.id)
       OR (NEW.expense_adjustment_id IS NOT NULL
           AND adjustment.expense_id IS DISTINCT FROM debt.expense_id) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF debt.status IN ('superseded', 'written_off') THEN
        RAISE EXCEPTION 'the debt is closed' USING ERRCODE = 'check_violation';
    END IF;
    SELECT coalesce(sum(l.amount), 0) INTO outstanding
      FROM qrza.debt_ledger_entries l WHERE l.debt_id = NEW.debt_id;

    IF NEW.entry_type = 'origination' THEN
        IF pg_trigger_depth() < 2 OR NEW.amount <> debt.original_amount THEN
            RAISE EXCEPTION 'origination entries are written with the debt'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    ELSIF NEW.entry_type = 'settlement' THEN
        IF pg_trigger_depth() < 2 OR settlement.status IS DISTINCT FROM 'completed'
           OR NEW.amount <> -settlement.amount THEN
            RAISE EXCEPTION 'settlement entries are written by the settlement'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    ELSIF NEW.entry_type = 'write_off' THEN
        IF app.member_role(debt.workspace_id) IS DISTINCT FROM 'owner'
           OR NEW.amount <> -outstanding THEN
            RAISE EXCEPTION 'only the owner writes off, and only the whole balance'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF EXISTS (
            SELECT 1 FROM qrza.settlements s WHERE s.debt_id = debt.id AND s.status = 'pending'
        ) THEN
            RAISE EXCEPTION 'pending_settlements_exist' USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        IF debt.origin_revision_id IS DISTINCT FROM adjustment.from_revision_id THEN
            RAISE EXCEPTION 'only debts of the replaced revision are superseded'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.amount <> -outstanding OR EXISTS (
            SELECT 1 FROM qrza.settlements s
            WHERE s.debt_id = debt.id AND s.status IN ('completed', 'pending')
        ) THEN
            RAISE EXCEPTION 'only an unsettled debt is superseded, in full'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    IF NEW.entry_type <> 'origination' AND NOT app.group_is_writable(debt.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF outstanding + NEW.amount < 0 THEN
        RAISE EXCEPTION 'that is more than is still owed' USING ERRCODE = 'check_violation';
    END IF;
    NEW.outstanding_after := outstanding + NEW.amount;
    NEW.actor_user_id := me;
    NEW.created_at := now();
    RETURN NEW;
END $$;

CREATE FUNCTION app.guard_settlement_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    debt qrza.debts%ROWTYPE;
    pending numeric(18, 2);
    policy text;
    me uuid := app.current_user_id();
BEGIN
    PERFORM app.ledger_lock('qrza.debt:' || NEW.debt_id::text);
    SELECT * INTO debt FROM qrza.debts d WHERE d.id = NEW.debt_id;
    IF debt.id IS NULL OR NEW.workspace_id IS DISTINCT FROM app.current_workspace()
       OR debt.workspace_id <> NEW.workspace_id OR debt.group_id <> NEW.group_id
       OR NOT (app.can_access_group(debt.group_id)
               OR me IN (debt.debtor_user_id, debt.creditor_user_id)) THEN
        RAISE EXCEPTION 'not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT app.group_is_writable(NEW.group_id) THEN
        RAISE EXCEPTION 'the group is archived' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.payer_user_id <> debt.debtor_user_id
           OR NEW.recipient_user_id <> debt.creditor_user_id
           OR NEW.currency IS DISTINCT FROM debt.currency THEN
            RAISE EXCEPTION 'the settlement does not match the debt'
                USING ERRCODE = 'check_violation';
        END IF;
        IF debt.status NOT IN ('open', 'partially_settled') THEN
            RAISE EXCEPTION 'the debt is not open' USING ERRCODE = 'check_violation';
        END IF;
        -- Pending settlements hold their amount until they are answered.
        SELECT coalesce(sum(s.amount), 0) INTO pending
          FROM qrza.settlements s WHERE s.debt_id = debt.id AND s.status = 'pending';
        IF NEW.amount > debt.outstanding_amount - pending THEN
            RAISE EXCEPTION 'that is more than is still owed' USING ERRCODE = 'check_violation';
        END IF;
        SELECT w.settlement_policy INTO policy FROM qrza.workspaces w WHERE w.id = NEW.workspace_id;
        NEW.recorded_by := me;
        NEW.policy_applied := policy;
        -- A recipient recording money they received needs no confirmation.
        NEW.status := CASE WHEN me = NEW.recipient_user_id OR policy = 'automatic'
                           THEN 'completed' ELSE 'pending' END;
        NEW.completed_at := CASE WHEN NEW.status = 'completed' THEN now() END;
        NEW.responded_by := NULL;
        NEW.responded_at := NULL;
        NEW.response_note := NULL;
        NEW.created_at := now();
        RETURN NEW;
    END IF;

    IF (NEW.id, NEW.workspace_id, NEW.group_id, NEW.debt_id, NEW.payer_user_id,
        NEW.recipient_user_id, NEW.recorded_by, NEW.amount, NEW.currency, NEW.method, NEW.note,
        NEW.policy_applied, NEW.idempotency_key, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.group_id, OLD.debt_id, OLD.payer_user_id,
        OLD.recipient_user_id, OLD.recorded_by, OLD.amount, OLD.currency, OLD.method, OLD.note,
        OLD.policy_applied, OLD.idempotency_key, OLD.created_at) THEN
        RAISE EXCEPTION 'a settlement cannot be rewritten' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status <> 'pending' OR NOT (
        (NEW.status IN ('completed', 'rejected') AND me = OLD.recipient_user_id)
        OR (NEW.status = 'cancelled' AND me = OLD.recorded_by)
    ) THEN
        RAISE EXCEPTION 'not allowed to move this settlement'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.responded_by := me;
    NEW.responded_at := now();
    NEW.completed_at := CASE WHEN NEW.status = 'completed' THEN now() END;
    RETURN NEW;
END $$;

-- Leaving or being removed waits until the person's balances in the group are zero.
CREATE FUNCTION app.guard_participant_balance() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF OLD.status = 'active' AND NEW.status <> 'active' AND EXISTS (
        SELECT 1 FROM qrza.debts d
        WHERE d.group_id = OLD.group_id
          AND OLD.user_id IN (d.debtor_user_id, d.creditor_user_id)
          AND d.status IN ('open', 'partially_settled')
    ) THEN
        RAISE EXCEPTION 'open_balances: settle or write off balances first'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- L9: the base currency is fixed once the workspace has an expense.
CREATE FUNCTION app.guard_workspace_currency() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.base_currency IS DISTINCT FROM OLD.base_currency THEN
        PERFORM app.ledger_lock('workspace-currency:' || OLD.id::text);
        IF EXISTS (SELECT 1 FROM qrza.expenses e WHERE e.workspace_id = OLD.id) THEN
            RAISE EXCEPTION 'the currency is fixed once the workspace has an expense'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;

-- Checked at commit for every expense a transaction touched, against its
-- current revision: the revision exists and is mirrored, L1, L2, and L3 (the
-- live debts are the current revision's and match each person's paid minus
-- share, from those who owe to those who are owed).
CREATE FUNCTION app.check_expense() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    eid uuid;
    exp qrza.expenses%ROWTYPE;
    rev qrza.expense_revisions%ROWTYPE;
    paid numeric(18, 2);
    shared numeric(18, 2);
    percent numeric;
    bad_inputs integer;
BEGIN
    -- Each table names the expense differently; plpgsql resolves a field only
    -- on the branch that runs.
    IF TG_TABLE_NAME = 'expenses' THEN
        eid := NEW.id;
    ELSIF TG_TABLE_NAME IN ('expense_revisions', 'debts') THEN
        eid := NEW.expense_id;
    ELSIF TG_TABLE_NAME = 'debt_ledger_entries' THEN
        SELECT d.expense_id INTO eid FROM qrza.debts d WHERE d.id = NEW.debt_id;
    ELSE
        SELECT r.expense_id INTO eid FROM qrza.expense_revisions r WHERE r.id = NEW.revision_id;
    END IF;
    SELECT * INTO exp FROM qrza.expenses e WHERE e.id = eid;
    SELECT * INTO rev FROM qrza.expense_revisions r
    WHERE r.expense_id = eid AND r.revision_no = exp.current_revision_no;
    IF rev.id IS NULL THEN
        RAISE EXCEPTION 'the expense has no current revision' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        SELECT 1 FROM qrza.expense_revisions r
        WHERE r.expense_id = eid AND r.revision_no > exp.current_revision_no
    ) THEN
        RAISE EXCEPTION 'a new revision was not made current' USING ERRCODE = 'check_violation';
    END IF;
    IF rev.revision_no > 1 AND NOT EXISTS (
        SELECT 1 FROM qrza.expense_adjustments a WHERE a.to_revision_id = rev.id
    ) THEN
        RAISE EXCEPTION 'a new revision needs its adjustment' USING ERRCODE = 'check_violation';
    END IF;
    IF (rev.title, rev.amount, rev.category_id, rev.expense_date, rev.split_method,
        CASE WHEN rev.kind = 'reversal' THEN 'reversed' ELSE 'active' END)
       IS DISTINCT FROM
       (exp.title, exp.amount, exp.category_id, exp.expense_date, exp.split_method, exp.status)
    THEN
        RAISE EXCEPTION 'the expense does not match its current revision'
            USING ERRCODE = 'check_violation';
    END IF;

    SELECT coalesce(sum(p.amount), 0) INTO paid
      FROM qrza.expense_payers p WHERE p.revision_id = rev.id;
    SELECT coalesce(sum(s.share_amount), 0), sum(s.input_percent),
           count(*) FILTER (WHERE
               (s.input_exact IS NOT NULL) <> (rev.split_method = 'exact')
            OR (s.input_percent IS NOT NULL) <> (rev.split_method = 'percentage')
            OR (s.input_shares IS NOT NULL) <> (rev.split_method = 'shares')
            OR (rev.split_method = 'exact' AND s.input_exact <> s.share_amount))
      INTO shared, percent, bad_inputs
      FROM qrza.expense_splits s WHERE s.revision_id = rev.id;
    IF paid <> rev.amount THEN
        RAISE EXCEPTION 'L1: the payers do not add up to the expense'
            USING ERRCODE = 'check_violation';
    END IF;
    IF shared <> rev.amount THEN
        RAISE EXCEPTION 'L2: the shares do not add up to the expense'
            USING ERRCODE = 'check_violation';
    END IF;
    IF rev.kind <> 'reversal' AND NOT EXISTS (
        SELECT 1 FROM qrza.expense_splits s WHERE s.revision_id = rev.id
    ) THEN
        RAISE EXCEPTION 'L2: an expense needs at least one split' USING ERRCODE = 'check_violation';
    END IF;
    IF bad_inputs > 0 OR (rev.split_method = 'percentage' AND percent <> 100) THEN
        RAISE EXCEPTION 'split inputs do not match the % method', rev.split_method
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (
        SELECT 1 FROM qrza.debts d
        WHERE d.expense_id = eid AND d.status <> 'superseded' AND d.origin_revision_id <> rev.id
    ) THEN
        RAISE EXCEPTION 'L3: debts of an earlier revision are still live'
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        WITH net AS (
            SELECT x.user_id, sum(x.delta) AS amount FROM (
                SELECT p.user_id, p.amount AS delta FROM qrza.expense_payers p
                 WHERE p.revision_id = rev.id
                UNION ALL
                SELECT s.user_id, -s.share_amount FROM qrza.expense_splits s
                 WHERE s.revision_id = rev.id
            ) x GROUP BY x.user_id
        ), live AS (
            SELECT d.debtor_user_id, d.creditor_user_id, d.current_amount FROM qrza.debts d
             WHERE d.expense_id = eid AND d.status <> 'superseded'
        ), owed AS (
            SELECT y.user_id, sum(y.delta) AS amount FROM (
                SELECT l.creditor_user_id AS user_id, l.current_amount AS delta FROM live l
                UNION ALL
                SELECT l.debtor_user_id, -l.current_amount FROM live l
            ) y GROUP BY y.user_id
        )
        SELECT 1 FROM net FULL JOIN owed ON owed.user_id = net.user_id
         WHERE coalesce(net.amount, 0) <> coalesce(owed.amount, 0)
        UNION ALL
        SELECT 1 FROM live l
          LEFT JOIN net debtor ON debtor.user_id = l.debtor_user_id
          LEFT JOIN net creditor ON creditor.user_id = l.creditor_user_id
         WHERE coalesce(debtor.amount, 0) >= 0 OR coalesce(creditor.amount, 0) <= 0
    ) THEN
        RAISE EXCEPTION 'L3: the debts do not match what each person paid and owes'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END $$;
"""

DEFINER_FUNCTIONS = (
    "app.ledger_lock(text)",
    "app.ledger_lock_shared(text)",
    "app.is_active_participant(uuid, uuid)",
    "app.guard_expense_write()",
    "app.guard_revision_insert()",
    "app.guard_revision_part()",
    "app.guard_adjustment_insert()",
    "app.guard_debt_write()",
    "app.guard_ledger_entry()",
    "app.guard_settlement_write()",
    "app.guard_participant_balance()",
    "app.guard_workspace_currency()",
    "app.check_expense()",
)

# Writes made for the caller, as the caller, so RLS still applies.
INVOKER_SQL = """
CREATE FUNCTION app.forbid_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE FUNCTION app.originate_debt() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO qrza.debt_ledger_entries (workspace_id, debt_id, entry_type, amount,
                                          outstanding_after, actor_user_id)
    VALUES (NEW.workspace_id, NEW.id, 'origination', NEW.original_amount, 0,
            app.current_user_id());
    RETURN NULL;
END $$;

CREATE FUNCTION app.apply_ledger_entry() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    -- guard_debt_write recomputes the amounts and status from the ledger.
    UPDATE qrza.debts SET updated_at = now() WHERE id = NEW.debt_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'the debt could not be updated' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION app.record_settlement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO qrza.settlement_status_history (workspace_id, settlement_id, from_status,
                                                to_status, actor_user_id, note)
    VALUES (NEW.workspace_id, NEW.id,
            CASE WHEN TG_OP = 'UPDATE' THEN OLD.status END, NEW.status,
            app.current_user_id(),
            CASE WHEN TG_OP = 'UPDATE' THEN NEW.response_note ELSE NEW.note END);
    IF NEW.status = 'completed' THEN
        INSERT INTO qrza.debt_ledger_entries (workspace_id, debt_id, entry_type, amount,
                                              outstanding_after, settlement_id, actor_user_id)
        VALUES (NEW.workspace_id, NEW.debt_id, 'settlement', -NEW.amount, 0, NEW.id,
                app.current_user_id());
    END IF;
    RETURN NULL;
END $$;

-- Wrappers the policies use.
CREATE FUNCTION app.can_write_in_group(g uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT app.is_group_participant(g)
       AND app.member_role(app.current_workspace()) IS DISTINCT FROM 'viewer'
$$;

CREATE FUNCTION app.can_edit_expense(author uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT author = app.current_user_id() OR app.has_role(ARRAY['owner', 'admin'])
$$;
"""

INVOKER_FUNCTIONS = (
    "app.forbid_change()",
    "app.originate_debt()",
    "app.apply_ledger_entry()",
    "app.record_settlement()",
    "app.can_write_in_group(uuid)",
    "app.can_edit_expense(uuid)",
)

TRIGGERS_SQL = """
CREATE TRIGGER guard_expense_write BEFORE INSERT OR UPDATE ON qrza.expenses
    FOR EACH ROW EXECUTE FUNCTION app.guard_expense_write();
CREATE TRIGGER guard_revision_insert BEFORE INSERT ON qrza.expense_revisions
    FOR EACH ROW EXECUTE FUNCTION app.guard_revision_insert();
CREATE TRIGGER guard_revision_part BEFORE INSERT ON qrza.expense_payers
    FOR EACH ROW EXECUTE FUNCTION app.guard_revision_part();
CREATE TRIGGER guard_revision_part BEFORE INSERT ON qrza.expense_splits
    FOR EACH ROW EXECUTE FUNCTION app.guard_revision_part();
CREATE TRIGGER guard_adjustment_insert BEFORE INSERT ON qrza.expense_adjustments
    FOR EACH ROW EXECUTE FUNCTION app.guard_adjustment_insert();
CREATE TRIGGER guard_debt_write BEFORE INSERT OR UPDATE ON qrza.debts
    FOR EACH ROW EXECUTE FUNCTION app.guard_debt_write();
CREATE TRIGGER originate_debt AFTER INSERT ON qrza.debts
    FOR EACH ROW EXECUTE FUNCTION app.originate_debt();
CREATE TRIGGER guard_ledger_entry BEFORE INSERT ON qrza.debt_ledger_entries
    FOR EACH ROW EXECUTE FUNCTION app.guard_ledger_entry();
CREATE TRIGGER apply_ledger_entry AFTER INSERT ON qrza.debt_ledger_entries
    FOR EACH ROW EXECUTE FUNCTION app.apply_ledger_entry();
CREATE TRIGGER guard_settlement_write BEFORE INSERT OR UPDATE ON qrza.settlements
    FOR EACH ROW EXECUTE FUNCTION app.guard_settlement_write();
CREATE TRIGGER record_settlement AFTER INSERT OR UPDATE ON qrza.settlements
    FOR EACH ROW EXECUTE FUNCTION app.record_settlement();
CREATE TRIGGER guard_participant_balance BEFORE UPDATE ON qrza.group_participants
    FOR EACH ROW EXECUTE FUNCTION app.guard_participant_balance();
CREATE TRIGGER guard_workspace_currency BEFORE UPDATE ON qrza.workspaces
    FOR EACH ROW EXECUTE FUNCTION app.guard_workspace_currency();

CREATE CONSTRAINT TRIGGER check_expense AFTER INSERT OR UPDATE ON qrza.expenses
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.check_expense();
CREATE CONSTRAINT TRIGGER check_expense AFTER INSERT ON qrza.expense_revisions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.check_expense();
CREATE CONSTRAINT TRIGGER check_expense AFTER INSERT ON qrza.expense_payers
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.check_expense();
CREATE CONSTRAINT TRIGGER check_expense AFTER INSERT ON qrza.expense_splits
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.check_expense();
CREATE CONSTRAINT TRIGGER check_expense AFTER INSERT ON qrza.debts
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.check_expense();
CREATE CONSTRAINT TRIGGER check_expense AFTER INSERT ON qrza.debt_ledger_entries
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.check_expense();
"""

POLICIES_SQL = """
CREATE POLICY expenses_select ON qrza.expenses FOR SELECT
    USING (workspace_id = app.current_workspace() AND app.can_access_group(group_id));
CREATE POLICY expenses_insert ON qrza.expenses FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND app.can_write_in_group(group_id)
    );
CREATE POLICY expenses_update ON qrza.expenses FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND app.can_write_in_group(group_id) AND app.can_edit_expense(created_by)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.can_write_in_group(group_id) AND app.can_edit_expense(created_by)
    );

-- Children of an expense are visible when the expense is (the subquery runs
-- under the caller's RLS), and written only by someone who may edit it.
CREATE POLICY expense_revisions_select ON qrza.expense_revisions FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.expenses e WHERE e.id = expense_id)
    );
CREATE POLICY expense_revisions_insert ON qrza.expense_revisions FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND EXISTS (
            SELECT 1 FROM qrza.expenses e
            WHERE e.id = expense_id
              AND app.can_write_in_group(e.group_id) AND app.can_edit_expense(e.created_by)
        )
    );

CREATE POLICY expense_payers_select ON qrza.expense_payers FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.expense_revisions r WHERE r.id = revision_id)
    );
CREATE POLICY expense_payers_insert ON qrza.expense_payers FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND EXISTS (
            SELECT 1 FROM qrza.expense_revisions r JOIN qrza.expenses e ON e.id = r.expense_id
            WHERE r.id = revision_id AND r.created_by = app.current_user_id()
              AND app.can_write_in_group(e.group_id)
        )
    );

CREATE POLICY expense_splits_select ON qrza.expense_splits FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.expense_revisions r WHERE r.id = revision_id)
    );
CREATE POLICY expense_splits_insert ON qrza.expense_splits FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND EXISTS (
            SELECT 1 FROM qrza.expense_revisions r JOIN qrza.expenses e ON e.id = r.expense_id
            WHERE r.id = revision_id AND r.created_by = app.current_user_id()
              AND app.can_write_in_group(e.group_id)
        )
    );

CREATE POLICY expense_adjustments_select ON qrza.expense_adjustments FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.expenses e WHERE e.id = expense_id)
    );
CREATE POLICY expense_adjustments_insert ON qrza.expense_adjustments FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND created_by = app.current_user_id()
        AND EXISTS (
            SELECT 1 FROM qrza.expenses e
            WHERE e.id = expense_id
              AND app.can_write_in_group(e.group_id) AND app.can_edit_expense(e.created_by)
        )
    );

-- People always see debts they are part of, even after leaving the group.
CREATE POLICY debts_select ON qrza.debts FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND (app.can_access_group(group_id)
             OR app.current_user_id() IN (debtor_user_id, creditor_user_id))
    );
CREATE POLICY debts_insert ON qrza.debts FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.can_write_in_group(group_id)
        AND EXISTS (
            SELECT 1 FROM qrza.expense_revisions r
            WHERE r.id = origin_revision_id AND r.created_by = app.current_user_id()
        )
    );
-- Only the ledger recompute (a trigger) updates a debt, and guard_debt_write
-- derives every changeable column from the ledger.
CREATE POLICY debts_update ON qrza.debts FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND pg_trigger_depth() > 0
        AND (app.can_access_group(group_id)
             OR app.current_user_id() IN (debtor_user_id, creditor_user_id))
    );

CREATE POLICY debt_ledger_entries_select ON qrza.debt_ledger_entries FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.debts d WHERE d.id = debt_id)
    );
CREATE POLICY debt_ledger_entries_insert ON qrza.debt_ledger_entries FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND actor_user_id = app.current_user_id()
        AND EXISTS (SELECT 1 FROM qrza.debts d WHERE d.id = debt_id)
        AND (
            (entry_type IN ('origination', 'settlement') AND pg_trigger_depth() > 0)
            OR (entry_type = 'write_off' AND app.has_role(ARRAY['owner']))
            OR (entry_type = 'supersede'
                AND EXISTS (
                    SELECT 1 FROM qrza.expense_adjustments a
                    WHERE a.id = expense_adjustment_id
                      AND a.created_by = app.current_user_id()
                ))
        )
    );

CREATE POLICY settlements_select ON qrza.settlements FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND (app.current_user_id() IN (payer_user_id, recipient_user_id)
             OR app.can_access_group(group_id))
    );
CREATE POLICY settlements_insert ON qrza.settlements FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND recorded_by = app.current_user_id()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
    );
CREATE POLICY settlements_update ON qrza.settlements FOR UPDATE
    USING (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
    )
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND app.current_user_id() IN (payer_user_id, recipient_user_id)
    );

CREATE POLICY settlement_status_history_select ON qrza.settlement_status_history FOR SELECT
    USING (
        workspace_id = app.current_workspace()
        AND EXISTS (SELECT 1 FROM qrza.settlements s WHERE s.id = settlement_id)
    );
CREATE POLICY settlement_status_history_insert ON qrza.settlement_status_history FOR INSERT
    WITH CHECK (
        workspace_id = app.current_workspace()
        AND actor_user_id = app.current_user_id()
        AND pg_trigger_depth() > 0
        AND EXISTS (SELECT 1 FROM qrza.settlements s WHERE s.id = settlement_id)
    );
"""


def _run(script: str) -> None:
    for statement in split_statements(script):
        op.execute(statement)


def upgrade() -> None:
    _run(TABLES_SQL)

    tables = ", ".join(f"qrza.{t}" for t in TABLES)
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(f"GRANT SELECT ON {tables}, qrza.categories TO qrza_policy")
    _run(DEFINER_SQL)
    _run(INVOKER_SQL)
    for fn in (*DEFINER_FUNCTIONS, *INVOKER_FUNCTIONS):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    for fn in ("app.can_write_in_group(uuid)", "app.can_edit_expense(uuid)"):
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_app, qrza_readonly")
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"ALTER FUNCTION {fn} OWNER TO qrza_policy")
    # Attaching a trigger needs EXECUTE for the table owner. Grants made before
    # the owner change are rewritten to the new owner, so grant as qrza_policy.
    op.execute("SET LOCAL ROLE qrza_policy")
    for fn in DEFINER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO qrza_owner")
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    _run(TRIGGERS_SQL)
    for table in APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER forbid_change BEFORE UPDATE OR DELETE ON qrza.{table}"
            " FOR EACH ROW EXECUTE FUNCTION app.forbid_change()"
        )
        op.execute(
            f"CREATE TRIGGER forbid_truncate BEFORE TRUNCATE ON qrza.{table}"
            " FOR EACH STATEMENT EXECUTE FUNCTION app.forbid_change()"
        )

    for table in TABLES:
        op.execute(f"ALTER TABLE qrza.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE qrza.{table} FORCE ROW LEVEL SECURITY")
    _run(POLICIES_SQL)

    op.execute(f"GRANT SELECT, INSERT ON {', '.join(f'qrza.{t}' for t in APPEND_ONLY)} TO qrza_app")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE ON {', '.join(f'qrza.{t}' for t in MUTABLE)} TO qrza_app"
    )
    op.execute(f"GRANT SELECT ON {tables} TO qrza_readonly")


def downgrade() -> None:
    op.execute("DROP TRIGGER guard_participant_balance ON qrza.group_participants")
    op.execute("DROP TRIGGER guard_workspace_currency ON qrza.workspaces")
    op.execute(f"DROP TABLE {', '.join(f'qrza.{t}' for t in reversed(TABLES))}")
    for fn in (*INVOKER_FUNCTIONS, *DEFINER_FUNCTIONS):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("REVOKE SELECT ON qrza.categories FROM qrza_policy")
