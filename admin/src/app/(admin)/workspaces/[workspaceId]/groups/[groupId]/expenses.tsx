"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { Modal } from "@/components/modal";
import { ShowMore } from "@/components/show-more";
import { useAllPages } from "@/lib/client/all-pages";
import { dialogs } from "@/lib/client/dialogs";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { formatAmount } from "@/lib/client/money";
import { useAccount } from "@/lib/client/session";
import type { Category, ExpenseSummary, Participant } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

import { ExpenseForm } from "./expenses/expense-form";

const LIMIT = 100;

/** What the list can be narrowed by, named as the API's parameters. An empty one is not sent. */
const FILTERS = ["q", "paid_by", "category_id", "from", "to"] as const;
type ExpenseFilters = Partial<Record<(typeof FILTERS)[number], string>>;

/** The group's expenses, newest expense date first, a page at a time, and a way to add one. */
export function Expenses({ onAdded }: { onAdded: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const account = useAccount();
  // A new object on each apply, so the list starts again from its first page.
  const [filters, setFilters] = useState<ExpenseFilters>({});
  const filtered = Object.keys(filters).length > 0;
  const query = new URLSearchParams(readQuery);
  query.set("limit", String(LIMIT));
  for (const [name, value] of Object.entries(filters)) query.set(name, value);
  const base = `/workspaces/${workspace.id}/groups/${group.id}/expenses`;
  const list = useCursorList<ExpenseSummary>(`${base}?${query}`, filters);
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
      <FilterForm onApply={setFilters} />
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && (
        <p className="muted">{filtered ? "No expenses match." : "No expenses yet."}</p>
      )}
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

/** The search box, always shown, and the filters behind a disclosure; all applied together on submit. */
function FilterForm({ onApply }: { onApply: (filters: ExpenseFilters) => void }) {
  const { workspace } = useWorkspace();
  const { group, readQuery } = useGroup();
  const base = `/workspaces/${workspace.id}`;
  // A list that fails to load leaves its filter with "Anyone" or "Any" only.
  const people = useAllPages<Participant>(`${base}/groups/${group.id}/participants${readQuery}`).load;
  const categories = useAllPages<Category>(`${base}/categories`).load;
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const next: ExpenseFilters = {};
    for (const name of FILTERS) {
      const value = String(form.get(name) ?? "").trim();
      if (value) next[name] = value;
    }
    if (next.from && next.to && next.from > next.to) {
      setError("The start date must be on or before the end date.");
      return;
    }
    setError(null);
    onApply(next);
  }

  function clear() {
    setError(null);
    onApply({});
  }

  return (
    <form onSubmit={submit} onReset={clear} className="stack" aria-label="Search expenses">
      <label>
        Search
        <input type="search" name="q" maxLength={120} placeholder="Title or description" />
      </label>
      <details>
        <summary>Filter</summary>
        <div className="row card">
          <label>
            Paid by
            <select name="paid_by" defaultValue="">
              <option value="">Anyone</option>
              {people.state === "ready" &&
                people.data.map((person) => (
                  <option key={person.user_id} value={person.user_id}>
                    {person.display_name}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Category
            <select name="category_id" defaultValue="">
              <option value="">Any</option>
              {categories.state === "ready" &&
                categories.data.map((category) => (
                  <option key={category.id} value={category.id}>
                    {category.name}
                  </option>
                ))}
            </select>
          </label>
          <label>
            From
            <input type="date" name="from" />
          </label>
          <label>
            To
            <input type="date" name="to" />
          </label>
        </div>
      </details>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
      <div className="row">
        <button type="submit">Search</button>
        <button type="reset" className="secondary">
          Clear
        </button>
      </div>
    </form>
  );
}
