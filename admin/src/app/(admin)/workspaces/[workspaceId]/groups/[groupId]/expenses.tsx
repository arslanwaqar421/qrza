"use client";

import Link from "next/link";

import { ErrorText } from "@/components/error-text";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { formatAmount } from "@/lib/client/money";
import type { ExpenseSummary, Page } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const LIMIT = 200;

/** The group's expenses, newest expense date first. */
export function Expenses() {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const query = readQuery ? `${readQuery}&limit=${LIMIT}` : `?limit=${LIMIT}`;
  const { load } = useLoad<Page<ExpenseSummary>>(`/workspaces/${workspace.id}/groups/${group.id}/expenses${query}`);
  const base = `/workspaces/${workspace.id}/groups/${group.id}/expenses`;
  const view = oversight ? "?view=oversight" : "";
  const canAdd = useCanRecordExpense();

  return (
    <section className="stack">
      <h3>Expenses</h3>
      {canAdd && (
        <p>
          <Link href={`${base}/new`}>Add an expense</Link>
        </p>
      )}
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && load.data.items.length === 0 && <p className="muted">No expenses yet.</p>}
      {load.state === "ready" && load.data.items.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Date</th>
              <th>Expense</th>
              <th>Amount</th>
              <th>Added by</th>
            </tr>
          </thead>
          <tbody>
            {load.data.items.map((expense) => (
              <tr key={expense.id}>
                <td>{expense.expense_date}</td>
                <td>
                  <Link href={`${base}/${expense.id}${view}`}>{expense.title}</Link>
                  {expense.status === "reversed" && <span className="muted"> (reversed)</span>}
                </td>
                <td>
                  {expense.amount.currency} {formatAmount(expense.amount.amount)?.text ?? "?"}
                </td>
                <td>{expense.created_by.display_name ?? "Former member"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {load.state === "ready" && load.data.next_offset !== null && (
        <p className="muted">Showing the first {LIMIT}.</p>
      )}
    </section>
  );
}
