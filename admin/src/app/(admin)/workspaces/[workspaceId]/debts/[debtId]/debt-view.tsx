"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { PageLoading } from "@/components/loading";
import { BackLink } from "@/components/page-head";
import { Hero } from "@/components/totals";
import { api } from "@/lib/client/api";
import { localDate } from "@/lib/client/dates";
import { isUuid } from "@/lib/client/ids";
import {
  DEBT_STATUS_LABEL,
  LEDGER_ENTRY_LABEL,
  SETTLEMENT_METHOD_LABEL,
  SETTLEMENT_STATUS_LABEL,
} from "@/lib/client/labels";
import { formatAmount } from "@/lib/client/money";
import { canOversee, canWriteOffDebt, isGuest } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { DebtDetail, Person, SettlementMethod, SettlementStatus } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

import { moneyText } from "../debt-list";

/**
 * One debt: who owes whom, its ledger and the payments recorded against it.
 * ``?view=oversight`` reads it as a workspace Owner or Admin (read-only).
 */
export function DebtView() {
  const { workspace } = useWorkspace();
  const account = useAccount();
  const { debtId } = useParams<{ debtId: string }>();
  const oversight = useSearchParams().get("view") === "oversight" && canOversee(workspace);
  const valid = isUuid(debtId);
  // Kept with the debt it is about: Next.js reuses this page (and its state) for
  // another debt, so a result or an open confirmation must never carry over.
  const [writeOff, setWriteOff] = useState<{ debtId: string; result: { error: unknown } | "done" } | null>(null);
  const { load, reload } = useLoad<DebtDetail>(
    valid ? `/workspaces/${workspace.id}/debts/${debtId}${oversight ? "?oversight=true" : ""}` : null,
  );

  if (!valid) return <p className="fail">That debt doesn&apos;t exist.</p>;
  if (load.state === "loading") return <PageLoading />;
  if (load.state === "failed") return <ErrorText error={load.error} />;

  const debt = load.data;
  const name = (person: Person) =>
    person.id === account.id ? "You" : (person.display_name ?? "Former member");
  /** The same person after a verb: "paid you", not "paid You". */
  const whom = (person: Person) => (person.id === account.id ? "you" : name(person));
  const actor = (id: string) =>
    id === account.id
      ? "You"
      : id === debt.debtor.id
        ? name(debt.debtor)
        : id === debt.creditor.id
          ? name(debt.creditor)
          : "Someone else";
  const currency = debt.original.currency;
  // Ledger changes are signed: a payment or write-off reads "-PKR 500.00".
  const amount = (decimal: string) => {
    const formatted = formatAmount(decimal);
    if (formatted === null) return `${currency} ?`;
    return `${formatted.sign < 0 ? "-" : ""}${currency} ${formatted.text}`;
  };
  const view = oversight ? "?view=oversight" : "";
  const result = writeOff !== null && writeOff.debtId === debt.id ? writeOff.result : null;

  return (
    <section className="stack">
      {isGuest(workspace) ? (
        <BackLink href={`/workspaces/${workspace.id}/groups/${debt.group_id}`}>Back to the group</BackLink>
      ) : (
        <BackLink href={`/workspaces/${workspace.id}/debts`}>All your debts</BackLink>
      )}
      <h1>
        {name(debt.debtor)} {debt.debtor.id === account.id ? "owe" : "owes"} {whom(debt.creditor)}
      </h1>
      <Hero currency={debt.outstanding.currency} amount={debt.outstanding.amount} />
      {oversight && <p className="muted">You&apos;re viewing this debt as a workspace admin. It is read-only here.</p>}
      <dl className="facts">
        <dt>Debt</dt>
        <dd>
          {moneyText(debt.current)}
          {debt.current.amount !== debt.original.amount && (
            <span className="muted"> (first {moneyText(debt.original)})</span>
          )}
        </dd>
        <dt>Status</dt>
        <dd>{DEBT_STATUS_LABEL[debt.status] ?? debt.status}</dd>
        <dt>Expense</dt>
        <dd>
          <Link href={`/workspaces/${workspace.id}/groups/${debt.group_id}/expenses/${debt.expense_id}${view}`}>
            {debt.expense_title ?? "The expense"}
          </Link>
        </dd>
        <dt>Created</dt>
        <dd>{localDate(debt.created_at)}</dd>
        {debt.settled_at && (
          <>
            <dt>Closed</dt>
            <dd>{localDate(debt.settled_at)}</dd>
          </>
        )}
      </dl>

      <h2>Ledger</h2>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Date</th>
              <th>Entry</th>
              <th className="number">Change</th>
              <th className="number">Still owed after</th>
            </tr>
          </thead>
          <tbody>
            {debt.entries.map((entry, index) => (
              <tr key={`${entry.created_at}:${index}`}>
                <td>{localDate(entry.created_at)}</td>
                <td>
                  {LEDGER_ENTRY_LABEL[entry.entry_type] ?? entry.entry_type}
                  <span className="muted"> by {actor(entry.actor_id)}</span>
                </td>
                <td className="number">{amount(entry.amount)}</td>
                <td className="number">{amount(entry.outstanding_after)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2>Payments</h2>
      {debt.settlements.length === 0 ? (
        <p className="muted">No payments recorded against this debt.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Amount</th>
                <th>Method</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {debt.settlements.map((s) => (
                <tr key={s.id}>
                  <td>{localDate(s.created_at)}</td>
                  <td>{amount(s.amount)}</td>
                  <td>{SETTLEMENT_METHOD_LABEL[s.method as SettlementMethod] ?? "Other"}</td>
                  <td>{SETTLEMENT_STATUS_LABEL[s.status as SettlementStatus] ?? s.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {result === "done" && (
        <p role="status" className="ok">
          The debt is written off.
        </p>
      )}
      {result !== null && result !== "done" && <ErrorText error={result.error} />}
      {canWriteOffDebt(workspace, debt, account.id, oversight) && (
        <WriteOff
          key={debt.id}
          debt={debt}
          onResult={(outcome) => {
            setWriteOff({ debtId: debt.id, result: outcome });
            // Show the debt as it is now: closed, or changed meanwhile (paid, or a payment recorded).
            reload();
          }}
        />
      )}
      {workspace.role === "owner" &&
        !oversight &&
        debt.debtor.id !== account.id &&
        (debt.status === "open" || debt.status === "partially_settled") &&
        debt.settlements.some((s) => s.status === "pending") && (
          <p className="muted">
            A payment on this debt is waiting for an answer, so it can&apos;t be written off until that payment is
            confirmed, rejected or cancelled.
          </p>
        )}
    </section>
  );
}

/** The Owner closes the debt for its whole outstanding amount, after confirming. */
function WriteOff({ debt, onResult }: { debt: DebtDetail; onResult: (result: { error: unknown } | "done") => void }) {
  const { workspace } = useWorkspace();
  const account = useAccount();
  const [confirming, setConfirming] = useState(false);
  const [understood, setUnderstood] = useState(false);
  const [busy, setBusy] = useState(false);
  const who = (person: Person) => (person.id === account.id ? "you" : (person.display_name ?? "a former member"));

  async function writeOff() {
    setBusy(true);
    try {
      await api<DebtDetail>(`/workspaces/${workspace.id}/debts/${debt.id}/write-off`, { method: "POST" });
      setConfirming(false);
      onResult("done");
    } catch (caught) {
      onResult({ error: caught });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack" aria-label="Write off">
      <h2>Write off</h2>
      {!confirming ? (
        <>
          <p className="muted">
            As the workspace owner you can close this debt without payment, for example so someone can leave a group.
          </p>
          <div>
            <button
              type="button"
              className="danger"
              onClick={() => {
                setConfirming(true);
                setUnderstood(false);
              }}
            >
              Write off this debt…
            </button>
          </div>
        </>
      ) : (
        <>
          <p>
            Write off {moneyText(debt.outstanding)} that {who(debt.debtor)} still owes {who(debt.creditor)}? Nobody will owe this amount any more. This can&apos;t be undone.
          </p>
          <label className="row">
            <input type="checkbox" checked={understood} onChange={(event) => setUnderstood(event.target.checked)} />I
            understand that this can&apos;t be undone
          </label>
          <div className="row">
            <button type="button" className="danger" disabled={!understood || busy} onClick={writeOff}>
              {busy ? "Writing off…" : `Write off ${moneyText(debt.outstanding)}`}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => {
                setConfirming(false);
                setUnderstood(false);
              }}
            >
              Cancel
            </button>
          </div>
        </>
      )}
    </section>
  );
}
