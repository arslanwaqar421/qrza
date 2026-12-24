"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { ShowMore } from "@/components/show-more";
import { api } from "@/lib/client/api";
import { useCanRecordExpense, useGroup, useParticipantNames } from "@/lib/client/group";
import { RECURRING_STATUS_LABEL, recurringFailureText, scheduleText } from "@/lib/client/labels";
import { formatAmount } from "@/lib/client/money";
import { canControlRecurring, canEditRecurring } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { RecurringExpense } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

/** The group's recurring and scheduled expenses. There is no oversight read of them. */
export function RecurringList() {
  const { oversight } = useGroup();
  if (oversight) return <p className="muted">Recurring expenses aren&apos;t shown through oversight.</p>;
  return <List />;
}

function List() {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const account = useAccount();
  const canRecord = useCanRecordExpense();
  const names = useParticipantNames();
  const base = `/workspaces/${workspace.id}/groups/${group.id}`;
  const list = useCursorList<RecurringExpense>(`${base}/recurring-expenses`);
  const { load, items } = list;
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  /** One action on an item; the list is read again, after a refusal too, as the item may have changed. */
  async function act(item: RecurringExpense, action: "pause" | "resume" | "skip" | "delete", body?: unknown) {
    const path = `/workspaces/${workspace.id}/recurring-expenses/${item.id}`;
    setBusy(true);
    setError(null);
    try {
      if (action === "delete") await api(path, { method: "DELETE" });
      else await api(`${path}/${action}`, { method: "POST", body });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
      list.reload();
    }
  }

  function resume(item: RecurringExpense) {
    // The API's dates are UTC days, and resuming never adds a day that has passed.
    const passed = item.rule === "once" && item.start_date < new Date().toISOString().slice(0, 10);
    const question =
      `The date of ${item.template.title} has passed, so resuming ends it without adding it. ` +
      "To keep it, change its date first. Resume anyway?";
    if (passed && !window.confirm(question)) return;
    void act(item, "resume");
  }

  function skip(item: RecurringExpense) {
    if (!window.confirm(`Skip ${item.template.title} on ${item.next_occurrence}?`)) return;
    void act(item, "skip", { date: item.next_occurrence });
  }

  function remove(item: RecurringExpense) {
    const question = `Delete ${item.template.title}? No more expenses will be added. Those already added stay.`;
    if (!window.confirm(question)) return;
    void act(item, "delete");
  }

  return (
    <section className="stack">
      <h3>Recurring expenses</h3>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && <p className="muted">No recurring or scheduled expenses yet.</p>}
      {items.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Expense</th>
              <th>Amount</th>
              <th>Schedule</th>
              <th>Next date</th>
              <th>Created by</th>
              <th>Status</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => {
              const ended = item.status === "ended";
              const controls = canRecord && canControlRecurring(workspace, item, account.id);
              const { title, amount } = item.template;
              return (
                <tr key={item.id}>
                  <td>
                    {title}
                    {item.last_error_code !== null && (
                      <p className="fail">{recurringFailureText(item.last_error_code)}</p>
                    )}
                  </td>
                  <td>
                    {amount.currency} {formatAmount(amount.amount)?.text ?? "?"}
                  </td>
                  <td>
                    {scheduleText(item.rule, item.interval)}
                    {item.end_date !== null && <p className="muted">Ends on {item.end_date}</p>}
                  </td>
                  <td>
                    {ended ? "—" : item.next_occurrence}
                    {!ended && item.skipped_dates.length > 0 && (
                      <p className="muted">Skipping {item.skipped_dates.join(", ")}</p>
                    )}
                  </td>
                  <td>{names === null ? "…" : (names.get(item.created_by) ?? "Former participant")}</td>
                  <td>{RECURRING_STATUS_LABEL[item.status]}</td>
                  <td>
                    <div className="row">
                      {canRecord && canEditRecurring(workspace, item, account.id) && (
                        <Link href={`${base}/recurring/${item.id}/edit`}>Edit</Link>
                      )}
                      {controls && item.status === "active" && (
                        <button type="button" className="secondary" disabled={busy} onClick={() => act(item, "pause")}>
                          Pause
                        </button>
                      )}
                      {controls && item.status === "paused" && (
                        <button type="button" className="secondary" disabled={busy} onClick={() => resume(item)}>
                          Resume
                        </button>
                      )}
                      {controls && item.status === "active" && item.rule !== "once" && (
                        <button type="button" className="secondary" disabled={busy} onClick={() => skip(item)}>
                          Skip next
                        </button>
                      )}
                      {controls && (
                        <button type="button" className="secondary" disabled={busy} onClick={() => remove(item)}>
                          Delete
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <ShowMore list={list} />
    </section>
  );
}
