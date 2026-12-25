"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { useAllPages } from "@/lib/client/all-pages";
import { api, ApiError } from "@/lib/client/api";
import { amountPattern, currencyExponent } from "@/lib/client/currencies";
import { dialogs } from "@/lib/client/dialogs";
import { useCanRecordExpense, useParticipantNames } from "@/lib/client/group";
import { newIdempotencyKey } from "@/lib/client/ids";
import { SETTLEMENT_METHOD_LABEL } from "@/lib/client/labels";
import { formatAmount, fromMinor, toMinor } from "@/lib/client/money";
import { useAccount } from "@/lib/client/session";
import type { Expense, ExpenseDebt, Settlement, SettlementMethod } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

import { Proofs } from "../../proofs";
import { PayeeAccounts } from "./payee-accounts";

const PAYABLE = new Set(["open", "partially_settled"]);
const METHODS = Object.keys(SETTLEMENT_METHOD_LABEL) as SettlementMethod[];

/**
 * Record a payment against one of this expense's debts. Only the two people on a
 * debt may record one (backend settlements service), never through oversight.
 */
export function RecordPayment({ expense, onRecorded }: { expense: Expense; onRecorded: () => void }) {
  const canWrite = useCanRecordExpense();
  const account = useAccount();
  const names = useParticipantNames();
  // Kept here so the message stays once the debt is paid off and the form goes away.
  const [done, setDone] = useState<{ message: string; settlement: Settlement } | null>(null);
  if (!canWrite || expense.status !== "active") return null;
  const debts = expense.debts.filter(
    (debt) =>
      PAYABLE.has(debt.status) &&
      (debt.debtor_id === account.id || debt.creditor_id === account.id) &&
      (formatAmount(debt.outstanding)?.sign ?? 0) > 0,
  );
  const name = (id: string) => (id === account.id ? "you" : (names?.get(id) ?? "a former participant"));
  return (
    <>
      {done && (
        <>
          <p className="ok">{done.message}</p>
          <Proofs key={done.settlement.id} settlement={done.settlement} />
        </>
      )}
      {debts.length > 0 && (
        <PaymentForm
          debts={debts}
          currency={expense.amount.currency}
          name={name}
          me={account.id}
          onStart={() => setDone(null)}
          onStale={onRecorded}
          onRecorded={(message, settlement) => {
            setDone({ message, settlement });
            onRecorded();
          }}
        />
      )}
    </>
  );
}

function PaymentForm({
  debts,
  currency,
  name,
  me,
  onStart,
  onStale,
  onRecorded,
}: {
  debts: ExpenseDebt[];
  currency: string;
  name: (id: string) => string;
  /** The signed-in user: when they are the one paying, the payee's accounts show. */
  me: string;
  onStart: () => void;
  onStale: () => void;
  onRecorded: (message: string, settlement: Settlement) => void;
}) {
  const { workspace } = useWorkspace();
  const [debtId, setDebtId] = useState(debts[0].id);
  // null means "what is still owed on the chosen debt".
  const [amount, setAmount] = useState<string | null>(null);
  const [method, setMethod] = useState("");
  const [note, setNote] = useState("");
  // One key per payment: a retry of the same request is replayed, never recorded twice.
  const [key, setKey] = useState(newIdempotencyKey);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const debt = debts.find((d) => d.id === debtId) ?? debts[0];
  // Payments waiting for confirmation already count against the debt (backend
  // settlements service), so the default is what is left after them.
  const pending = useAllPages<Settlement>(`/workspaces/${workspace.id}/settlements?debt_id=${debt.id}&status=pending`);
  const exponent = currencyExponent(currency);
  const left =
    pending.load.state === "ready" ? unclaimed(debt.outstanding, pending.load.data, exponent) : debt.outstanding;
  const waiting = (toMinor(left, exponent) ?? BigInt(1)) <= BigInt(0);
  const value = amount ?? left;
  const describe = (d: ExpenseDebt) =>
    `${capitalise(name(d.debtor_id))} paying ${name(d.creditor_id)} (${currency} ${formatAmount(d.outstanding)?.text ?? "?"} owed)`;

  async function record(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = `${currency} ${formatAmount(value)?.text ?? value}`;
    const sure = await dialogs.confirm({
      title: `Record ${text}?`,
      text: `Paid by ${name(debt.debtor_id)} to ${name(debt.creditor_id)}.`,
      action: "Record it",
    });
    if (!sure) return;
    setBusy(true);
    setError(null);
    onStart();
    try {
      const settlement = await api<Settlement>(`/workspaces/${workspace.id}/settlements`, {
        method: "POST",
        body: {
          debt_id: debt.id,
          amount: { amount: value, currency },
          method,
          ...(note.trim() ? { note: note.trim() } : {}),
        },
        idempotencyKey: key,
      });
      setKey(newIdempotencyKey());
      pending.reload();
      setAmount(null);
      setMethod("");
      setNote("");
      onRecorded(
        settlement.status === "pending"
          ? `Payment recorded. It counts once ${name(settlement.recipient.id)} confirms it.`
          : "Payment recorded.",
        settlement,
      );
    } catch (caught) {
      setError(caught);
      // The key went with other details (an earlier try that did get through):
      // show what is recorded now and start a new payment. Any other failure
      // keeps the key, so a retry is replayed instead of recorded twice.
      if (caught instanceof ApiError && caught.code === "idempotency_key_reused") {
        setKey(newIdempotencyKey());
        pending.reload();
        onStale();
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={record} className="stack card" aria-label="Record a payment">
      <h2>Record a payment</h2>
      {debts.length > 1 ? (
        <label>
          Debt
          <select
            value={debt.id}
            onChange={(event) => {
              setDebtId(event.target.value);
              setAmount(null);
            }}
          >
            {debts.map((d) => (
              <option key={d.id} value={d.id}>
                {describe(d)}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p>{describe(debt)}</p>
      )}
      {debt.debtor_id === me && <PayeeAccounts key={debt.creditor_id} userId={debt.creditor_id} name={name(debt.creditor_id)} />}
      {waiting ? (
        <p className="muted">The rest of this debt is waiting for confirmation.</p>
      ) : (
        <>
          <label>
            Amount ({currency})
            <input
              name="amount"
              value={value}
              onChange={(event) => setAmount(event.target.value)}
              required
              inputMode="decimal"
              pattern={amountPattern(currency)}
            />
          </label>
          <label>
            How it was paid
            <select name="method" value={method} onChange={(event) => setMethod(event.target.value)} required>
              <option value="" disabled>
                Choose how it was paid
              </option>
              {METHODS.map((m) => (
                <option key={m} value={m}>
                  {SETTLEMENT_METHOD_LABEL[m]}
                </option>
              ))}
            </select>
          </label>
          <label>
            Note (optional)
            <textarea
              name="note"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              maxLength={500}
              rows={2}
            />
          </label>
          <div className="row">
            <button type="submit" disabled={busy}>
              Record payment
            </button>
          </div>
        </>
      )}
      {error !== null && <ErrorText error={error} />}
    </form>
  );
}

/** ``outstanding`` less the pending payments, exactly in minor units of ``exponent`` places. */
function unclaimed(outstanding: string, payments: Settlement[], exponent: number): string {
  let left = toMinor(outstanding, exponent);
  for (const payment of payments) {
    const paid = toMinor(payment.amount.amount, exponent);
    if (left === null || paid === null) return outstanding;
    left -= paid;
  }
  return left === null ? outstanding : fromMinor(left, exponent);
}

function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
