"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { PageLoading } from "@/components/loading";
import { BackLink, PageHead } from "@/components/page-head";
import { Hero } from "@/components/totals";
import { api } from "@/lib/client/api";
import { localDate } from "@/lib/client/dates";
import { dialogs } from "@/lib/client/dialogs";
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
  if (load.state === "loading") return <PageLoading />;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  // The address names the group; an expense from another group is not shown under it.
  if (load.data.group_id !== group.id) return <p className="fail">That expense doesn&apos;t exist.</p>;

  return (
    <>
      <div className="stack">
        <BackLink href={groupHref}>Back to {group.name}</BackLink>
        <ExpenseHead expense={load.data} />
      </div>
      <div className="cols">
        <div className="stack wide">
          <ExpenseDetails expense={load.data} />
          <Receipts expense={load.data} onChanged={reload} />
        </div>
        <div className="stack wide">
          <RecordPayment expense={load.data} onRecorded={reload} />
          {/* Keyed so half-typed text never moves to another expense. */}
          <Comments key={load.data.id} expense={load.data} />
          <History path={`${path}/history${readQuery}`} revision={load.data.revision_no} />
          {/* Routes stay mounted (cacheComponents keeps them in hidden Activity boundaries), so the
              form's own state is reset whenever the revision it would send as If-Match changes. */}
          <Changes
            key={`${load.data.id}:${load.data.revision_no}`}
            expense={load.data}
            path={path}
            onReversed={reload}
          />
        </div>
      </div>
    </>
  );
}

function ExpenseHead({ expense }: { expense: Expense }) {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  const account = useAccount();
  const editable = !oversight && group.status === "active" && canChangeExpense(workspace, expense, account.id);
  return (
    <>
      <PageHead
        title={
          <>
            {expense.title}
            {expense.status === "reversed" && <span className="muted"> (reversed)</span>}
          </>
        }
        sub={`Added by ${expense.created_by.display_name ?? "a former member"}, ${expense.expense_date}`}
      >
        {editable && (
          <Link
            className="button quiet"
            href={`/workspaces/${workspace.id}/groups/${group.id}/expenses/${expense.id}/edit`}
          >
            Edit expense
          </Link>
        )}
      </PageHead>
      <Hero currency={expense.amount.currency} amount={expense.amount.amount} />
      {expense.description && <p>{expense.description}</p>}
    </>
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
      {expense.debts.length > 0 && (
        <section className="stack" aria-label="Who owes whom">
          <h2>Who owes whom</h2>
          <ul className="list">
            {expense.debts.map((debt) => (
              <li key={debt.id} className="line">
                <span className="grow">
                  <Link className="title cover" href={`/workspaces/${workspace.id}/debts/${debt.id}${view}`}>
                    {name(debt.debtor_id)} owes {name(debt.creditor_id)}
                  </Link>
                  {debt.outstanding !== debt.original && (
                    <span className="sub">
                      of {currency} {amountText(debt.original)}
                    </span>
                  )}
                </span>
                <span className="amount">
                  {currency} {amountText(debt.outstanding)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="stack" aria-label="Details">
        <h2>Details</h2>
        <dl className="facts">
          <dt>Category</dt>
          <dd>{expense.category.name ?? "Removed category"}</dd>
          <dt>Split</dt>
          <dd>{METHOD_LABEL[expense.split_method]}</dd>
        </dl>
        <table>
          <caption>Paid by</caption>
          <tbody>
            {expense.payers.map((payer) => (
              <tr key={payer.user_id}>
                <td>{name(payer.user_id)}</td>
                <td className="number">
                  {currency} {amountText(payer.amount)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <table>
          <caption>Shares</caption>
          <tbody>
            {expense.splits.map((split) => (
              <tr key={split.user_id}>
                <td>{name(split.user_id)}</td>
                <td className="number">
                  {currency} {amountText(split.share)}
                  {splitInput(split) && <span className="muted"> ({splitInput(split)})</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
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
      <h2>History</h2>
      {load.state === "loading" && <PageLoading />}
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
    const sure = await dialogs.confirm({
      title: `Reverse ${expense.title}?`,
      text: "Its shares stop counting toward balances.",
      action: "Reverse expense",
      stop: true,
    });
    if (!sure) return;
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
    <details>
      <summary>Added by mistake?</summary>
      <form onSubmit={reverse} className="stack card" aria-label="Reverse expense">
        <p className="muted">Reversing it takes it out of everyone&apos;s balances. It stays in the group&apos;s history.</p>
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
    </details>
  );
}
