"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { formatAmount } from "@/lib/client/money";
import { api } from "@/lib/client/api";
import type { CursorPage, ExpenseSummary } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const LIMIT = 100;

/** Pages loaded after the first, for the list at `path`. */
type More = { path: string; items: ExpenseSummary[]; next: string | null };

/** The group's expenses, newest expense date first, a page at a time. */
export function Expenses() {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const query = readQuery ? `${readQuery}&limit=${LIMIT}` : `?limit=${LIMIT}`;
  const base = `/workspaces/${workspace.id}/groups/${group.id}/expenses`;
  const path = `${base}${query}`;
  const { load } = useLoad<CursorPage<ExpenseSummary>>(path);
  const [more, setMore] = useState<More | null>(null);
  const [busy, setBusy] = useState(false);
  const [moreError, setMoreError] = useState<unknown>(null);
  const view = oversight ? "?view=oversight" : "";
  const canAdd = useCanRecordExpense();

  const extra = more?.path === path ? more : null;
  const items = load.state === "ready" ? [...load.data.data, ...(extra?.items ?? [])] : [];
  const next = load.state === "ready" ? (extra ? extra.next : load.data.next_cursor) : null;

  async function showMore() {
    if (next === null) return;
    setBusy(true);
    setMoreError(null);
    try {
      const page = await api<CursorPage<ExpenseSummary>>(`${path}&cursor=${encodeURIComponent(next)}`);
      setMore({ path, items: [...(extra?.items ?? []), ...page.data], next: page.next_cursor });
    } catch (error) {
      setMoreError(error);
    } finally {
      setBusy(false);
    }
  }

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
      {moreError !== null && <ErrorText error={moreError} />}
      {next !== null && (
        <p>
          <button type="button" onClick={showMore} disabled={busy}>
            {busy ? "Loading…" : "Show more"}
          </button>
        </p>
      )}
    </section>
  );
}
