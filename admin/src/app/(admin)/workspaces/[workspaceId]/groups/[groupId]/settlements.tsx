"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { ShowMore } from "@/components/show-more";
import { api } from "@/lib/client/api";
import { localDate } from "@/lib/client/dates";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { SETTLEMENT_METHOD_LABEL, SETTLEMENT_STATUS_LABEL } from "@/lib/client/labels";
import { formatAmount } from "@/lib/client/money";
import { useAccount } from "@/lib/client/session";
import type { Settlement } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

import { Proofs } from "./proofs";

const LIMIT = 100;
/** The longest note the API takes (settlements schemas.py). */
const NOTE_MAX = 500;

type Action = "confirm" | "reject" | "cancel";

/**
 * Payments recorded in the group, newest first. The recipient confirms or
 * rejects a pending one and the person who recorded it may cancel it; the API
 * decides, these buttons only follow its rules.
 */
export function Settlements({ onChanged }: { onChanged: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const account = useAccount();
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
    const text = `${settlement.amount.currency} ${formatAmount(settlement.amount.amount)?.text ?? "?"}`;
    let body: { note: string } | undefined;
    if (action === "reject") {
      const note = window.prompt(`Reject the ${text} payment? You can say why (optional).`);
      if (note === null) return;
      // The API counts characters (code points), so cut by those: a UTF-16 cut could
      // split an emoji's surrogate pair and be refused.
      const chars = Array.from(note.trim());
      if (chars.length > NOTE_MAX) {
        const keep = window.confirm(
          `Your note is longer than ${NOTE_MAX} characters, so only the first ${NOTE_MAX} will be sent. Reject anyway?`,
        );
        if (!keep) return;
      }
      const kept = chars.slice(0, NOTE_MAX).join("").trim();
      if (kept) body = { note: kept };
    } else {
      const question =
        action === "confirm"
          ? `Confirm you received ${text} from ${name(settlement.payer)}? The debt goes down by that much.`
          : `Cancel the ${text} payment you recorded?`;
      if (!window.confirm(question)) return;
    }
    setBusy(settlement.id);
    setError(null);
    try {
      await api<Settlement>(`${path}/${settlement.id}/${action}`, { method: "POST", body });
      reload();
      onChanged();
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
      <h3>Payments</h3>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && <p className="muted">No payments yet.</p>}
      {items.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Date</th>
              <th>Payment</th>
              <th>Amount</th>
              <th>Status</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {items.map((s) => {
              const pending = canWrite && s.status === "pending";
              const recipient = pending && s.recipient.id === account.id;
              const recorder = pending && s.recorded_by === account.id;
              return (
                <tr key={s.id}>
                  <td>{localDate(s.created_at)}</td>
                  <td>
                    {name(s.payer)} paid {whom(s.recipient)} by {SETTLEMENT_METHOD_LABEL[s.method] ?? "another way"} for{" "}
                    <Link href={`/workspaces/${workspace.id}/groups/${group.id}/expenses/${s.expense_id}${view}`}>
                      the expense
                    </Link>
                    {s.note && <span className="muted"> ({s.note})</span>}
                  </td>
                  <td>
                    {s.amount.currency} {formatAmount(s.amount.amount)?.text ?? "?"}
                  </td>
                  <td>
                    {SETTLEMENT_STATUS_LABEL[s.status] ?? s.status}
                    {s.response_note && <span className="muted"> ({s.response_note})</span>}
                  </td>
                  <td>
                    <div className="row">
                      <button
                        type="button"
                        className="secondary"
                        aria-expanded={open.has(s.id)}
                        onClick={() => toggle(s.id)}
                      >
                        Proofs
                      </button>
                    </div>
                    {open.has(s.id) && <Proofs settlement={s} />}
                    {(recipient || recorder) && (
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
                          <button
                            type="button"
                            className="secondary"
                            disabled={busy !== null}
                            onClick={() => act(s, "cancel")}
                          >
                            Cancel
                          </button>
                        )}
                      </div>
                    )}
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
