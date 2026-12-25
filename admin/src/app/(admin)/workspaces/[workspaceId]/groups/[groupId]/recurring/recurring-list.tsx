"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { ShowMore } from "@/components/show-more";
import { api } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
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

  async function resume(item: RecurringExpense) {
    // The API's dates are UTC days, and resuming never adds a day that has passed.
    const passed = item.rule === "once" && item.start_date < new Date().toISOString().slice(0, 10);
    const sure =
      !passed ||
      (await dialogs.confirm({
        title: "Its date has passed",
        text: `Resuming ends ${item.template.title} without adding it. To keep it, change its date first.`,
        action: "Resume anyway",
        stop: true,
      }));
    if (sure) void act(item, "resume");
  }

  async function skip(item: RecurringExpense) {
    const sure = await dialogs.confirm({
      title: `Skip ${item.next_occurrence}?`,
      text: `${item.template.title} won't be added that day. It carries on after it.`,
      action: "Skip",
    });
    if (sure) void act(item, "skip", { date: item.next_occurrence });
  }

  async function remove(item: RecurringExpense) {
    const sure = await dialogs.confirm({
      title: `Delete ${item.template.title}?`,
      text: "No more expenses will be added. Those already added stay.",
      action: "Delete",
      stop: true,
    });
    if (sure) void act(item, "delete");
  }

  return (
    <section className="stack">
      <h2>Recurring expenses</h2>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && <p className="muted">No recurring or scheduled expenses yet.</p>}
      {items.length > 0 && (
        <ul className="list">
          {items.map((item) => {
            const ended = item.status === "ended";
            const controls = canRecord && canControlRecurring(workspace, item, account.id);
            const { title, amount } = item.template;
            const by = names === null ? "…" : (names.get(item.created_by) ?? "Former participant");
            return (
              <li key={item.id}>
                <div className="head">
                  <div className="grow">
                    <p>
                      <strong>{title}</strong>{" "}
                      {item.status !== "active" && <span className="muted">({RECURRING_STATUS_LABEL[item.status]})</span>}
                    </p>
                    <p className="sub">
                      {scheduleText(item.rule, item.interval)}
                      {!ended && `, next on ${item.next_occurrence}`}, by {by}
                    </p>
                    {item.end_date !== null && <p className="sub">Ends on {item.end_date}</p>}
                    {!ended && item.skipped_dates.length > 0 && (
                      <p className="sub">Skipping {item.skipped_dates.join(", ")}</p>
                    )}
                  </div>
                  <span className="amount">
                    {amount.currency} {formatAmount(amount.amount)?.text ?? "?"}
                  </span>
                </div>
                {item.last_error_code !== null && <p className="fail">{recurringFailureText(item.last_error_code)}</p>}
                <div className="row">
                  {canRecord && canEditRecurring(workspace, item, account.id) && (
                    <Link href={`${base}/recurring/${item.id}/edit`}>Edit</Link>
                  )}
                  {controls && item.status === "active" && (
                    <button type="button" className="link" disabled={busy} onClick={() => act(item, "pause")}>
                      Pause
                    </button>
                  )}
                  {controls && item.status === "paused" && (
                    <button type="button" className="link" disabled={busy} onClick={() => resume(item)}>
                      Resume
                    </button>
                  )}
                  {controls && item.status === "active" && item.rule !== "once" && (
                    <button type="button" className="link" disabled={busy} onClick={() => skip(item)}>
                      Skip next
                    </button>
                  )}
                  {controls && (
                    <button type="button" className="link" disabled={busy} onClick={() => remove(item)}>
                      Delete
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <ShowMore list={list} />
    </section>
  );
}
