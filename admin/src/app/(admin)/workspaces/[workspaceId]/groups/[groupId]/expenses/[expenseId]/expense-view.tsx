"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { localDate } from "@/lib/client/dates";
import { useGroup, useParticipantNames } from "@/lib/client/group";
import { isUuid } from "@/lib/client/ids";
import { formatAmount, trimDecimal } from "@/lib/client/money";
import { canChangeExpense, isGuest } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Expense, ExpenseRevision, ExpenseSplit, SplitMethod } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

import { Comments } from "./comments";
import { Receipts } from "./receipts";
import { RecordPayment } from "./record-payment";

const METHOD_LABEL: Record<SplitMethod, string> = {
  equal: "Split equally",
  exact: "Exact amounts",
  percentage: "By percentage",
  shares: "By shares",
};

const KIND_LABEL: Record<ExpenseRevision["kind"], string> = {
  original: "Added",
  edit: "Edited",
  correction: "Corrected",
  reversal: "Reversed",
};

/** Plain amount text with separators, or "?" when the API sent something unreadable. */
function amountText(decimal: string): string {
  return formatAmount(decimal)?.text ?? "?";
}

export function ExpenseView() {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const { expenseId } = useParams<{ expenseId: string }>();
  const valid = isUuid(expenseId);
  const path = `/workspaces/${workspace.id}/expenses/${expenseId}`;
  const { load, reload } = useLoad<Expense>(valid ? `${path}${readQuery}` : null);
  const groupHref = `/workspaces/${workspace.id}/groups/${group.id}${oversight ? "?view=oversight" : ""}`;

  if (!valid) return <p className="fail">That expense doesn&apos;t exist.</p>;
  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  // The address names the group; an expense from another group is not shown under it.
  if (load.data.group_id !== group.id) return <p className="fail">That expense doesn&apos;t exist.</p>;

  return (
    <section className="stack">
      <p>
        <Link href={groupHref}>Back to {group.name}</Link>
      </p>
      <ExpenseDetails expense={load.data} />
      <Receipts expense={load.data} onChanged={reload} />
      <RecordPayment expense={load.data} onRecorded={reload} />
      <History path={`${path}/history${readQuery}`} revision={load.data.revision_no} />
      {/* Routes stay mounted (cacheComponents keeps them in hidden Activity boundaries), so the
          form's own state is reset whenever the revision it would send as If-Match changes. */}
      <Changes
        key={`${load.data.id}:${load.data.revision_no}`}
        expense={load.data}
        path={path}
        onReversed={reload}
      />
      {/* Keyed so half-typed text never moves to another expense. */}
      <Comments key={load.data.id} expense={load.data} />
    </section>
  );
}

function ExpenseDetails({ expense }: { expense: Expense }) {
  const { workspace } = useWorkspace();
  const { oversight } = useGroup();
  const view = oversight ? "?view=oversight" : "";
  const names = useParticipantNames();
  const name = (id: string) => names?.get(id) ?? "Former participant";
  const currency = expense.amount.currency;

  return (
    <>
      <h3>
        {expense.title}
        {expense.status === "reversed" && <span className="muted"> (reversed)</span>}
      </h3>
      <dl className="facts">
        <dt>Amount</dt>
        <dd>
          {currency} {amountText(expense.amount.amount)}
        </dd>
        <dt>Date</dt>
        <dd>{expense.expense_date}</dd>
        <dt>Category</dt>
        <dd>{expense.category.name ?? "Removed category"}</dd>
        <dt>Split</dt>
        <dd>{METHOD_LABEL[expense.split_method]}</dd>
        <dt>Added by</dt>
        <dd>{expense.created_by.display_name ?? "Former member"}</dd>
      </dl>
      {expense.description && <p>{expense.description}</p>}

      <h4>Paid by</h4>
      <table>
        <tbody>
          {expense.payers.map((payer) => (
            <tr key={payer.user_id}>
              <td>{name(payer.user_id)}</td>
              <td>
                {currency} {amountText(payer.amount)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <h4>Shares</h4>
      <table>
        <tbody>
          {expense.splits.map((split) => (
            <tr key={split.user_id}>
              <td>{name(split.user_id)}</td>
              <td>
                {currency} {amountText(split.share)}
                {splitInput(split) && <span className="muted"> ({splitInput(split)})</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {expense.debts.length > 0 && (
        <>
          <h4>Who owes whom</h4>
          <table>
            <tbody>
              {expense.debts.map((debt) => (
                <tr key={debt.id}>
                  <td>
                    <Link href={`/workspaces/${workspace.id}/debts/${debt.id}${view}`}>
                      {name(debt.debtor_id)} owes {name(debt.creditor_id)}
                    </Link>
                  </td>
                  <td>
                    {currency} {amountText(debt.outstanding)}
                    {debt.outstanding !== debt.original && (
                      <span className="muted">
                        {" "}
                        of {currency} {amountText(debt.original)}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

/** What the person put in for a percentage or shares split, for the Shares table. */
function splitInput(split: ExpenseSplit): string | null {
  // The API sends these as numeric text with four decimals ("60.0000", "2.0000").
  if (split.percent !== null) return `${trimDecimal(split.percent)}%`;
  if (split.shares !== null) {
    const shares = trimDecimal(split.shares);
    return `${shares} ${shares === "1" ? "share" : "shares"}`;
  }
  return null;
}

function History({ path, revision }: { path: string; revision: number }) {
  // ``revision`` changes after an edit or reversal, so the history is read again.
  const { load } = useLoad<{ items: ExpenseRevision[] }>(path, revision);
  return (
    <section className="stack">
      <h4>History</h4>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <ol className="bullets">
          {load.data.items.map((item) => (
            <li key={item.revision_no}>
              {KIND_LABEL[item.kind]} by {item.created_by.display_name ?? "a former member"} on{" "}
              {localDate(item.created_at)}: {item.amount.currency} {amountText(item.amount.amount)}
              {item.reason && <span className="muted"> ({item.reason})</span>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Changes({ expense, path, onReversed }: { expense: Expense; path: string; onReversed: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  const account = useAccount();
  const [error, setError] = useState<unknown>(null);
  const [noReason, setNoReason] = useState(false);
  const [busy, setBusy] = useState(false);

  if (isGuest(workspace) && group.status === "active" && workspace.status === "active") {
    if (expense.status !== "active" || expense.created_by.id !== account.id) return null;
    return (
      <p className="muted">
        Guests can&apos;t edit or reverse expenses. Ask someone who manages the group to do it.
      </p>
    );
  }
  if (oversight || group.status !== "active" || !canChangeExpense(workspace, expense, account.id)) return null;

  async function reverse(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
    // `required` lets spaces through; the API would refuse the empty reason.
    setNoReason(reason === "");
    if (reason === "") return;
    if (!window.confirm(`Reverse ${expense.title}? Its shares stop counting toward balances.`)) return;
    setBusy(true);
    setError(null);
    try {
      await api<Expense>(`${path}/reverse`, {
        method: "POST",
        body: { reason },
        ifMatch: `"${expense.revision_no}"`,
      });
      onReversed();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p>
        <Link href={`/workspaces/${workspace.id}/groups/${group.id}/expenses/${expense.id}/edit`}>Edit expense</Link>
      </p>
      <form onSubmit={reverse} className="stack card danger-zone" aria-label="Reverse expense">
        <label>
          Why reverse it?
          <textarea name="reason" required maxLength={500} rows={2} />
        </label>
        {noReason && (
          <p role="alert" className="fail">
            Give a reason.
          </p>
        )}
        {error !== null && <ErrorText error={error} />}
        <div className="row">
          <button type="submit" className="secondary" disabled={busy}>
            Reverse expense
          </button>
        </div>
      </form>
    </>
  );
}
