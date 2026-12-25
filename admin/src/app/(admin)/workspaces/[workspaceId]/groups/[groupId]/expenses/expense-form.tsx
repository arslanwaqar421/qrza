"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent, type InvalidEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { PageLoading } from "@/components/loading";
import { useAllPages } from "@/lib/client/all-pages";
import { api } from "@/lib/client/api";
import { amountPattern } from "@/lib/client/currencies";
import { useGroup } from "@/lib/client/group";
import { RECURRING_RULE_LABEL } from "@/lib/client/labels";
import { trimDecimal } from "@/lib/client/money";
import { isGuest } from "@/lib/client/permissions";
import type {
  Category,
  Expense,
  Participant,
  RecurringExpense,
  RecurringRule,
  RecurringTemplate,
  SplitMethod,
} from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

/** What the API takes for a percentage or a share count (schemas.py _WEIGHT). */
const WEIGHT = "[0-9]{1,8}(\\.[0-9]{1,4})?";
const MAX_PAYERS = 10;
const MAX_INTERVAL = 12;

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
function splitValue(split: RecurringTemplate["split"]["participants"][number]): string {
  if (split.amount != null) return split.amount;
  if (split.percent != null) return trimDecimal(split.percent);
  if (split.shares != null) return trimDecimal(split.shares);
  return "";
}

function today(): string {
  // YYYY-MM-DD in the person's own time zone.
  return new Date().toLocaleDateString("en-CA");
}

/** What the form is filled from when editing an expense or a recurring one. */
interface Initial {
  title: string;
  description: string | null;
  category: { id: string; name: string | null };
  date: string;
  currency: string;
  amount: string;
  payers: PayerRow[];
  method: SplitMethod;
  splits: RecurringTemplate["split"]["participants"];
}

function initialValues(expense?: Expense, recurring?: RecurringExpense): Initial | undefined {
  if (expense) {
    return {
      title: expense.title,
      description: expense.description,
      category: expense.category,
      date: expense.expense_date,
      currency: expense.amount.currency,
      amount: expense.amount.amount,
      payers: expense.payers,
      method: expense.split_method,
      splits: expense.splits,
    };
  }
  if (recurring) {
    const { template } = recurring;
    return {
      title: template.title,
      description: template.description,
      category: { id: template.category_id, name: null },
      date: recurring.start_date,
      currency: template.amount.currency,
      amount: template.amount.amount,
      payers: template.payers,
      method: template.split.method,
      splits: template.split.participants,
    };
  }
  return undefined;
}

/**
 * Add an expense to the group (once now, or recurring and scheduled with
 * "Repeat"), edit one (``expense``) as a new revision, or change what a
 * recurring one (``recurring``) adds in future.
 * People come from the group's active participants; the API checks the money
 * (payers add up to the amount, exact shares and percentages add up).
 */
export function ExpenseForm({
  expense,
  recurring,
  userId,
  onAdded,
}: {
  expense?: Expense;
  recurring?: RecurringExpense;
  userId: string;
  /** Called with a new expense instead of opening its page. */
  onAdded?: (expense: Expense) => void;
}) {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const router = useRouter();
  const people = useAllPages<Participant>(`/workspaces/${workspace.id}/groups/${group.id}/participants`).load;
  const categories = useAllPages<Category>(`/workspaces/${workspace.id}/categories`).load;

  if (people.state === "loading" || categories.state === "loading") return <PageLoading />;
  if (people.state === "failed") return <ErrorText error={people.error} />;
  if (categories.state === "failed") return <ErrorText error={categories.error} />;

  const active = people.data.filter((p) => p.status === "active");
  const base = `/workspaces/${workspace.id}/groups/${group.id}`;
  return (
    <Fields
      expense={expense}
      recurring={recurring}
      userId={userId}
      people={active}
      everyone={people.data}
      categories={categories.data}
      onSaved={(saved) => (onAdded && !expense ? onAdded(saved) : router.push(`${base}/expenses/${saved.id}`))}
      onScheduled={() => router.push(`${base}/recurring`)}
    />
  );
}

function Fields({
  expense,
  recurring,
  userId,
  people,
  everyone,
  categories,
  onSaved,
  onScheduled,
}: {
  expense?: Expense;
  recurring?: RecurringExpense;
  userId: string;
  /** Active participants: who can pay and share. */
  people: Participant[];
  /** Everyone who has been in the group, for names. */
  everyone: Participant[];
  categories: Category[];
  onSaved: (expense: Expense) => void;
  /** A recurring expense was added or changed. */
  onScheduled: () => void;
}) {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const initial = initialValues(expense, recurring);
  const currency = initial?.currency ?? workspace.base_currency;
  // What the API takes for an amount in this currency (no decimals for JPY).
  const amountRule = amountPattern(currency);
  const firstPayer = people.some((p) => p.user_id === userId) ? userId : (people[0]?.user_id ?? "");

  const initialShares = (): Shares =>
    Object.fromEntries(
      people.map((p) => {
        const split = initial?.splits.find((s) => s.user_id === p.user_id);
        return [p.user_id, { included: initial ? split !== undefined : true, value: split ? splitValue(split) : "" }];
      }),
    );

  // The revision the form was filled from, sent as If-Match: the parent remounts the form
  // (its key) for a newer revision, so the values and the precondition always match.
  const [baseRevision] = useState(expense?.revision_no);
  const [baseVersion] = useState(recurring?.version);
  // "" is an ordinary expense, added now; it is not offered for a recurring one.
  const [repeat, setRepeat] = useState<RecurringRule | "">(recurring?.rule ?? "");
  const repeating = repeat !== "" && repeat !== "once";
  const [amount, setAmount] = useState(initial?.amount ?? "");
  const [payers, setPayers] = useState<PayerRow[]>(
    initial?.payers.map((p) => ({ ...p })) ?? [{ user_id: firstPayer, amount: "" }],
  );
  const [method, setMethod] = useState<SplitMethod>(initial?.method ?? "equal");
  const [shares, setShares] = useState<Shares>(initialShares);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const more = useRef<HTMLDetailsElement>(null);
  // Open from the start where there is something in it to see: when changing an expense.
  useEffect(() => {
    if (initial && more.current) more.current.open = true;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only as the form appears
  }, []);

  const input = METHODS.find((m) => m.value === method)?.input ?? null;
  const name = (id: string) => everyone.find((p) => p.user_id === id)?.display_name ?? "Former participant";
  // People on the expense who are no longer in the group can't stay on it.
  const gone = initial
    ? [...initial.payers.map((p) => p.user_id), ...initial.splits.map((s) => s.user_id)].filter(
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
      if (expense) {
        onSaved(
          await api<Expense>(`/workspaces/${workspace.id}/expenses/${expense.id}`, {
            method: "PUT",
            body,
            ifMatch: `"${baseRevision}"`,
          }),
        );
        return;
      }
      let saved: Expense | null = null;
      if (repeat === "") {
        saved = await api<Expense>(`/workspaces/${workspace.id}/groups/${group.id}/expenses`, { method: "POST", body });
      } else {
        // The template is the expense without its date, which is when the schedule starts.
        const { expense_date, ...template } = body;
        const schedule = {
          template,
          rule: repeat,
          interval: repeating ? Number(text("interval")) : 1,
          start_date: expense_date,
          end_date: repeating ? text("end_date") || null : null,
        };
        if (recurring) {
          await api(`/workspaces/${workspace.id}/recurring-expenses/${recurring.id}`, {
            method: "PATCH",
            body: schedule,
            ifMatch: `"${baseVersion}"`,
          });
        } else {
          await api(`/workspaces/${workspace.id}/groups/${group.id}/recurring-expenses`, {
            method: "POST",
            body: schedule,
          });
        }
      }
      if (!recurring) {
        // Routes stay mounted in hidden Activity boundaries (cacheComponents), so this form
        // keeps its state after we navigate away. Empty it, so the next visit to "Add an
        // expense" starts fresh instead of showing (and resubmitting) this expense.
        element.reset();
        setRepeat("");
        setAmount("");
        setPayers([{ user_id: firstPayer, amount: "" }]);
        setMethod("equal");
        setShares(initialShares());
      }
      if (saved) onSaved(saved);
      else onScheduled();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const sharing = people.filter((p) => shares[p.user_id]?.included).length;

  /** Opens the fold around a refused field, then has the browser point to it, which it can't while hidden. */
  function openMore(event: InvalidEvent<HTMLDetailsElement>) {
    if (event.currentTarget.open) return;
    event.preventDefault();
    event.currentTarget.open = true;
    const { form } = event.target as Element as HTMLInputElement;
    // The fold's content only counts as shown once its opening animation is under way.
    requestAnimationFrame(() => requestAnimationFrame(() => form?.reportValidity()));
  }

  return (
    <form
      onSubmit={submit}
      className="stack"
      aria-label={recurring ? "Edit recurring expense" : expense ? "Edit expense" : "Add expense"}
    >
      {recurring && <p className="muted">Only future expenses change. Ones already added stay as they are.</p>}
      <label>
        What was it for?
        <input name="title" required maxLength={120} defaultValue={initial?.title ?? ""} />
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
      <label>
        Category
        <select name="category_id" required defaultValue={initial?.category.id ?? ""}>
          <option value="" disabled>
            Choose a category
          </option>
          {/* Keep an edited expense's category even when it isn't in the list any more,
              rather than silently switching it to another one. */}
          {initial && !categories.some((c) => c.id === initial.category.id) && (
            <option value={initial.category.id}>{initial.category.name ?? "Removed category"}</option>
          )}
          {categories.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      {/* What an ordinary expense leaves as it is. A refused field inside opens it again. */}
      <details ref={more} onInvalidCapture={openMore}>
        <summary>
          {METHODS.find((m) => m.value === method)?.label}, {sharing === 1 ? "1 person" : `${sharing} people`}. More
          options
        </summary>
        <div className="stack">
          <label>
            {repeat === "" ? "Date" : repeat === "once" ? "Date to add it" : "First date"}
            <input name="expense_date" type="date" required defaultValue={initial?.date ?? today()} />
          </label>
          {/* Recurring expenses are the workspace's own: a guest is offered none. */}
          {!expense && !isGuest(workspace) && (
            <label>
              Repeat
              <select name="repeat" value={repeat} onChange={(e) => setRepeat(e.target.value as RecurringRule | "")}>
                {!recurring && <option value="">Doesn&apos;t repeat</option>}
                {Object.entries(RECURRING_RULE_LABEL).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          )}
          {repeating && (
            <>
              <label>
                Every
                <input
                  name="interval"
                  type="number"
                  required
                  min={1}
                  max={MAX_INTERVAL}
                  step={1}
                  defaultValue={recurring?.interval ?? 1}
                />
              </label>
              <label>
                Ends on (optional)
                <input name="end_date" type="date" defaultValue={recurring?.end_date ?? ""} />
              </label>
            </>
          )}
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
          <label>
            Notes
            <textarea name="description" maxLength={1000} rows={2} defaultValue={initial?.description ?? ""} />
          </label>
        </div>
      </details>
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
      <div className="end-row">
        <button type="submit" disabled={busy}>
          {initial ? "Save changes" : "Add expense"}
        </button>
      </div>
    </form>
  );
}
