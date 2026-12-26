"use client";

import Link from "next/link";

import { ErrorText } from "@/components/error-text";
import { ShowMore } from "@/components/show-more";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { formatAmount } from "@/lib/client/money";
import type { ExpenseSummary } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

const LIMIT = 100;

/** The group's expenses, newest expense date first, a page at a time. */
export function Expenses() {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const query = readQuery ? `${readQuery}&limit=${LIMIT}` : `?limit=${LIMIT}`;
  const base = `/workspaces/${workspace.id}/groups/${group.id}/expenses`;
  const list = useCursorList<ExpenseSummary>(`${base}${query}`);
  const { load, items } = list;
  const view = oversight ? "?view=oversight" : "";
  const canAdd = useCanRecordExpense();

  return (
    <section className="stack">
      <h3>Expenses</h3>
      {canAdd && (
        <p>
          <Link className="button" href={`${base}/new`}>Add an expense</Link>
        </p>
      )}
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && <p className="muted">No expenses yet.</p>}
      {items.length > 0 && (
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
            {items.map((expense) => (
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
      <ShowMore list={list} />
    </section>
  );
}
