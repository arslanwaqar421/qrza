"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { Modal } from "@/components/modal";
import { ShowMore } from "@/components/show-more";
import { dialogs } from "@/lib/client/dialogs";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { formatAmount } from "@/lib/client/money";
import { useAccount } from "@/lib/client/session";
import type { ExpenseSummary } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

import { ExpenseForm } from "./expenses/expense-form";

const LIMIT = 100;

/** The group's expenses, newest expense date first, a page at a time, and a way to add one. */
export function Expenses({ onAdded }: { onAdded: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const account = useAccount();
  const query = readQuery ? `${readQuery}&limit=${LIMIT}` : `?limit=${LIMIT}`;
  const base = `/workspaces/${workspace.id}/groups/${group.id}/expenses`;
  const list = useCursorList<ExpenseSummary>(`${base}${query}`);
  const { load, items } = list;
  const view = oversight ? "?view=oversight" : "";
  const canAdd = useCanRecordExpense();
  const [adding, setAdding] = useState(false);
  // Marked in the list for a moment, so it is easy to find.
  const [fresh, setFresh] = useState<string | null>(null);

  function added(id: string) {
    setAdding(false);
    setFresh(id);
    dialogs.toast("Expense added");
    list.reload();
    onAdded();
  }

  return (
    <section className="stack" aria-label="Expenses">
      <div className="head">
        <h2 className="grow">Expenses</h2>
        {canAdd && (
          <button type="button" onClick={() => setAdding(true)}>
            Add expense
          </button>
        )}
      </div>
      {adding && (
        <Modal title="Add expense" onClose={() => setAdding(false)}>
          <ExpenseForm userId={account.id} onAdded={(expense) => added(expense.id)} />
        </Modal>
      )}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && <p className="muted">No expenses yet.</p>}
      {items.length > 0 && (
        <ul className="list">
          {items.map((expense) => (
            <li key={expense.id} className={expense.id === fresh ? "line fresh" : "line"}>
              <span className="grow">
                <Link className="title cover" href={`${base}/${expense.id}${view}`}>
                  {expense.title}
                </Link>
                <span className="sub">
                  Added by {expense.created_by.display_name ?? "a former member"}, <time>{expense.expense_date}</time>
                  {expense.status === "reversed" && " (reversed)"}
                </span>
              </span>
              <span className="amount">
                {expense.amount.currency} {formatAmount(expense.amount.amount)?.text ?? "?"}
              </span>
            </li>
          ))}
        </ul>
      )}
      <ShowMore list={list} />
    </section>
  );
}
