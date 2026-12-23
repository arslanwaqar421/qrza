"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { amountPattern } from "@/lib/client/currencies";
import { useGroup } from "@/lib/client/group";
import { trimDecimal } from "@/lib/client/money";
import type { Category, CursorPage, Expense, Participant, SplitMethod } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/** What the API takes for a percentage or a share count (schemas.py _WEIGHT). */
const WEIGHT = "[0-9]{1,8}(\\.[0-9]{1,4})?";
const MAX_PAYERS = 10;

const METHODS: { value: SplitMethod; label: string; input: string | null }[] = [
  { value: "equal", label: "Split equally", input: null },
  { value: "exact", label: "Exact amounts", input: "Amount" },
  { value: "percentage", label: "By percentage", input: "Percent" },
  { value: "shares", label: "By shares", input: "Shares" },
];

interface PayerRow {
  user_id: string;
  amount: string;
}

/** Each person sharing, with what they put in for the chosen method. */
type Shares = Record<string, { included: boolean; value: string }>;

/**
 * The value a split line holds for its method, to fill the form when editing.
 * Percentages and shares come as numeric text with four decimals ("2.0000").
 */
function splitValue(split: Expense["splits"][number]): string {
  if (split.amount !== null) return split.amount;
  if (split.percent !== null) return trimDecimal(split.percent);
  if (split.shares !== null) return trimDecimal(split.shares);
  return "";
}

function today(): string {
  // YYYY-MM-DD in the person's own time zone.
  return new Date().toLocaleDateString("en-CA");
}

/**
 * Add an expense to the group, or edit one (``expense``) as a new revision.
 * People come from the group's active participants; the API checks the money
 * (payers add up to the amount, exact shares and percentages add up).
 */
export function ExpenseForm({ expense, userId }: { expense?: Expense; userId: string }) {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const router = useRouter();
  const people = useLoad<CursorPage<Participant>>(
    `/workspaces/${workspace.id}/groups/${group.id}/participants?limit=100`,
  ).load;
  const categories = useLoad<CursorPage<Category>>(`/workspaces/${workspace.id}/categories?limit=100`).load;

  if (people.state === "loading" || categories.state === "loading") return <p className="muted">Loading…</p>;
  if (people.state === "failed") return <ErrorText error={people.error} />;
  if (categories.state === "failed") return <ErrorText error={categories.error} />;

  const active = people.data.data.filter((p) => p.status === "active");
  return (
    <Fields
      expense={expense}
      userId={userId}
      people={active}
      everyone={people.data.data}
      categories={categories.data.data}
      onSaved={(saved) => router.push(`/workspaces/${workspace.id}/groups/${group.id}/expenses/${saved.id}`)}
    />
  );
}

function Fields({
  expense,
  userId,
  people,
  everyone,
  categories,
  onSaved,
}: {
  expense?: Expense;
  userId: string;
  /** Active participants: who can pay and share. */
  people: Participant[];
  /** Everyone who has been in the group, for names. */
  everyone: Participant[];
  categories: Category[];
  onSaved: (expense: Expense) => void;
}) {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const currency = expense?.amount.currency ?? workspace.base_currency;
  // What the API takes for an amount in this currency (no decimals for JPY).
  const amountRule = amountPattern(currency);
  const firstPayer = people.some((p) => p.user_id === userId) ? userId : (people[0]?.user_id ?? "");

  const initialShares = (): Shares =>
    Object.fromEntries(
      people.map((p) => {
        const split = expense?.splits.find((s) => s.user_id === p.user_id);
        return [p.user_id, { included: expense ? split !== undefined : true, value: split ? splitValue(split) : "" }];
      }),
    );

  // The revision the form was filled from, sent as If-Match: the parent remounts the form
  // (its key) for a newer revision, so the values and the precondition always match.
  const [baseRevision] = useState(expense?.revision_no);
  const [amount, setAmount] = useState(expense?.amount.amount ?? "");
  const [payers, setPayers] = useState<PayerRow[]>(
    expense?.payers.map((p) => ({ ...p })) ?? [{ user_id: firstPayer, amount: "" }],
  );
  const [method, setMethod] = useState<SplitMethod>(expense?.split_method ?? "equal");
  const [shares, setShares] = useState<Shares>(initialShares);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const input = METHODS.find((m) => m.value === method)?.input ?? null;
  const name = (id: string) => everyone.find((p) => p.user_id === id)?.display_name ?? "Former participant";
  // People on the expense who are no longer in the group can't stay on it.
  const gone = expense
    ? [...expense.payers.map((p) => p.user_id), ...expense.splits.map((s) => s.user_id)].filter(
        (id, index, all) => all.indexOf(id) === index && !people.some((p) => p.user_id === id),
      )
    : [];

  function setPayer(index: number, change: Partial<PayerRow>) {
    setPayers((rows) => rows.map((row, i) => (i === index ? { ...row, ...change } : row)));
  }

  function setShare(id: string, change: Partial<Shares[string]>) {
    setShares((all) => ({ ...all, [id]: { ...all[id], ...change } }));
  }

  function changeMethod(next: SplitMethod) {
    // An amount, a percentage and a share count mean different things.
    setMethod(next);
    setShares((all) => Object.fromEntries(Object.entries(all).map(([id, s]) => [id, { ...s, value: "" }])));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    const field = { exact: "amount", percentage: "percent", shares: "shares" } as const;
    const body: Record<string, unknown> = {
      title: text("title"),
      description: text("description") || null,
      category_id: text("category_id"),
      expense_date: text("expense_date"),
      amount: { amount, currency },
      // One payer paid it all; with more, each says what they paid.
      payers: payers.length === 1 ? [{ user_id: payers[0].user_id, amount }] : payers,
      split: {
        method,
        participants: people
          .filter((p) => shares[p.user_id]?.included)
          .map((p) =>
            method === "equal"
              ? { user_id: p.user_id }
              : { user_id: p.user_id, [field[method]]: shares[p.user_id].value.trim() },
          ),
      },
    };
    if (expense && text("reason")) body.reason = text("reason");

    setBusy(true);
    setError(null);
    try {
      const saved = expense
        ? await api<Expense>(`/workspaces/${workspace.id}/expenses/${expense.id}`, {
            method: "PUT",
            body,
            ifMatch: `"${baseRevision}"`,
          })
        : await api<Expense>(`/workspaces/${workspace.id}/groups/${group.id}/expenses`, { method: "POST", body });
      if (!expense) {
        // Routes stay mounted in hidden Activity boundaries (cacheComponents), so this form
        // keeps its state after we navigate away. Empty it, so the next visit to "Add an
        // expense" starts fresh instead of showing (and resubmitting) this expense.
        element.reset();
        setAmount("");
        setPayers([{ user_id: firstPayer, amount: "" }]);
        setMethod("equal");
        setShares(initialShares());
      }
      onSaved(saved);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack card" aria-label={expense ? "Edit expense" : "Add expense"}>
      <label>
        Title
        <input name="title" required maxLength={120} defaultValue={expense?.title ?? ""} />
      </label>
      <label>
        Amount ({currency})
        <input
          name="amount"
          required
          inputMode="decimal"
          pattern={amountRule}
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
        />
      </label>
      <label>
        Date
        <input name="expense_date" type="date" required defaultValue={expense?.expense_date ?? today()} />
      </label>
      <label>
        Category
        <select name="category_id" required defaultValue={expense?.category.id ?? ""}>
          <option value="" disabled>
            Choose a category
          </option>
          {/* Keep an edited expense's category even when it isn't in the list any more,
              rather than silently switching it to another one. */}
          {expense && !categories.some((c) => c.id === expense.category.id) && (
            <option value={expense.category.id}>{expense.category.name ?? "Removed category"}</option>
          )}
          {categories.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Notes
        <textarea name="description" maxLength={1000} rows={2} defaultValue={expense?.description ?? ""} />
      </label>

      <fieldset className="stack">
        <legend>Paid by</legend>
        {payers.map((payer, index) => (
          <div className="row" key={index}>
            <select
              aria-label={`Payer ${index + 1}`}
              required
              value={payer.user_id}
              onChange={(e) => setPayer(index, { user_id: e.target.value })}
            >
              {!people.some((p) => p.user_id === payer.user_id) && (
                <option value={payer.user_id}>{name(payer.user_id)}</option>
              )}
              {people
                // Someone already chosen in another payer row isn't offered again.
                .filter(
                  (p) =>
                    p.user_id === payer.user_id || !payers.some((row, i) => i !== index && row.user_id === p.user_id),
                )
                .map((p) => (
                  <option key={p.user_id} value={p.user_id}>
                    {p.display_name}
                  </option>
                ))}
            </select>
            {payers.length > 1 && (
              <>
                <input
                  aria-label={`Payer ${index + 1} paid`}
                  required
                  inputMode="decimal"
                  pattern={amountRule}
                  value={payer.amount}
                  onChange={(e) => setPayer(index, { amount: e.target.value })}
                />
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setPayers((rows) => rows.filter((_, i) => i !== index))}
                >
                  Remove
                </button>
              </>
            )}
          </div>
        ))}
        {payers.length < MAX_PAYERS && people.length > payers.length && (
          <div className="row">
            <button
              type="button"
              className="secondary"
              onClick={() => {
                const next = people.find((p) => !payers.some((row) => row.user_id === p.user_id));
                if (next) setPayers((rows) => [...rows, { user_id: next.user_id, amount: "" }]);
              }}
            >
              Add another payer
            </button>
          </div>
        )}
      </fieldset>

      <fieldset className="stack">
        <legend>Shared by</legend>
        <label>
          Split
          <select name="method" value={method} onChange={(e) => changeMethod(e.target.value as SplitMethod)}>
            {METHODS.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
        </label>
        {people.map((p) => (
          <div className="row" key={p.user_id}>
            <label className="row">
              <input
                type="checkbox"
                checked={shares[p.user_id]?.included ?? false}
                onChange={(e) => setShare(p.user_id, { included: e.target.checked })}
              />
              {p.display_name}
            </label>
            {input && shares[p.user_id]?.included && (
              <input
                aria-label={`${input} for ${p.display_name}`}
                required
                inputMode="decimal"
                pattern={method === "exact" ? amountRule : WEIGHT}
                value={shares[p.user_id].value}
                onChange={(e) => setShare(p.user_id, { value: e.target.value })}
              />
            )}
          </div>
        ))}
      </fieldset>

      {gone.length > 0 && (
        <p className="muted">
          {gone.map(name).join(", ")} left the group and can&apos;t stay on this expense. They&apos;re left out of
          the shares; if they paid, choose who paid instead.
        </p>
      )}
      {expense && (
        <label>
          Why the change? (optional)
          <textarea name="reason" maxLength={500} rows={2} />
        </label>
      )}
      {error !== null && <ErrorText error={error} />}
      <div className="row">
        <button type="submit" disabled={busy}>
          {expense ? "Save changes" : "Add expense"}
        </button>
      </div>
    </form>
  );
}
