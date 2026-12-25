"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { ShowMore } from "@/components/show-more";
import { localDate } from "@/lib/client/dates";
import { dialogs } from "@/lib/client/dialogs";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { SETTLEMENT_METHOD_LABEL, SETTLEMENT_STATUS_LABEL } from "@/lib/client/labels";
import { useAccount } from "@/lib/client/session";
import type { Settlement } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { answerSettlement, askWhyRejected, settlementText, useWaiting } from "@/lib/client/waiting";
import { useWorkspace } from "@/lib/client/workspace";

import { Proofs } from "./proofs";

const LIMIT = 100;

type Action = "confirm" | "reject" | "cancel";

const DONE: Record<Action, string> = {
  confirm: "Payment confirmed",
  reject: "They will be told",
  cancel: "Payment cancelled",
};

/**
 * Payments recorded in the group, newest first. The recipient confirms or
 * rejects a pending one and the person who recorded it may cancel it; the API
 * decides, these buttons only follow its rules.
 */
export function Settlements({ onChanged }: { onChanged: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const account = useAccount();
  const waiting = useWaiting();
  const canWrite = useCanRecordExpense();
  const query = `?group_id=${group.id}&limit=${LIMIT}${readQuery ? `&${readQuery.slice(1)}` : ""}`;
  const path = `/workspaces/${workspace.id}/settlements`;
  const list = useCursorList<Settlement>(`${path}${query}`);
  const { load, reload, items } = list;
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // Rows whose proofs are shown; each reads its settlement only once opened.
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const view = oversight ? "?view=oversight" : "";
  const name = (person: Settlement["payer"]) =>
    person.id === account.id ? "You" : (person.display_name ?? "Former member");
  /** The same person after a verb: "paid you", not "paid You". */
  const whom = (person: Settlement["payer"]) => (person.id === account.id ? "you" : name(person));

  async function act(settlement: Settlement, action: Action) {
    const text = settlementText(settlement);
    let note: string | null = "";
    if (action === "reject") {
      note = await askWhyRejected(settlement);
      if (note === null) return;
    } else {
      const sure = await dialogs.confirm(
        action === "confirm"
          ? {
              title: "Did the money arrive?",
              text: `${name(settlement.payer)} says they paid you ${text}. Once you confirm, the debt goes down by that much.`,
              action: "Confirm payment",
            }
          : {
              title: "Cancel this payment?",
              text: `The ${text} payment you recorded won't count.`,
              action: "Cancel payment",
              dismiss: "Keep it",
              stop: true,
            },
      );
      if (!sure) return;
    }
    setBusy(settlement.id);
    setError(null);
    try {
      await answerSettlement(workspace.id, settlement, action, note);
      dialogs.toast(DONE[action]);
      reload();
      onChanged();
      waiting?.reload();
    } catch (caught) {
      setError(caught);
      // The payment may have changed meanwhile (e.g. settlement_not_pending):
      // show it as it is now, so its stale buttons go away.
      reload();
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="stack">
      <h2>Payments</h2>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && <p className="muted">No payments yet.</p>}
      {items.length > 0 && (
        <ul className="list">
          {items.map((s) => {
            const pending = canWrite && s.status === "pending";
            const recipient = pending && s.recipient.id === account.id;
            const recorder = pending && s.recorded_by === account.id;
            return (
              <li key={s.id}>
                <div className="head">
                  <div className="grow">
                    <p>
                      <strong>
                        {name(s.payer)} paid {whom(s.recipient)}
                      </strong>
                    </p>
                    <p className="sub">
                      {SETTLEMENT_METHOD_LABEL[s.method] ?? "Another way"} for{" "}
                      <Link href={`/workspaces/${workspace.id}/groups/${group.id}/expenses/${s.expense_id}${view}`}>
                        the expense
                      </Link>
                      , <time>{localDate(s.created_at)}</time>
                      {s.note && ` (${s.note})`}
                    </p>
                  </div>
                  <div className="end">
                    <p className="amount">{settlementText(s)}</p>
                    <p className="sub">
                      {SETTLEMENT_STATUS_LABEL[s.status] ?? s.status}
                      {s.response_note && ` (${s.response_note})`}
                    </p>
                  </div>
                </div>
                <div className="row">
                  {recipient && (
                    <>
                      <button type="button" disabled={busy !== null} onClick={() => act(s, "confirm")}>
                        Confirm
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy !== null}
                        onClick={() => act(s, "reject")}
                      >
                        Reject
                      </button>
                    </>
                  )}
                  {recorder && (
                    <button type="button" className="secondary" disabled={busy !== null} onClick={() => act(s, "cancel")}>
                      Cancel
                    </button>
                  )}
                  <button type="button" className="link" aria-expanded={open.has(s.id)} onClick={() => toggle(s.id)}>
                    Proofs
                  </button>
                </div>
                {open.has(s.id) && <Proofs settlement={s} />}
              </li>
            );
          })}
        </ul>
      )}
      <ShowMore list={list} />
    </section>
  );
}
