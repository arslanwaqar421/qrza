"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { ShowMore } from "@/components/show-more";
import { useAllPages } from "@/lib/client/all-pages";
import { localDate } from "@/lib/client/dates";
import { DEBT_STATUS_LABEL } from "@/lib/client/labels";
import { formatAmount } from "@/lib/client/money";
import { useAccount } from "@/lib/client/session";
import type { Debt, DebtStatus, Group, Person } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

export const DEBT_LIMIT = 100;

type Role = "" | "debtor" | "creditor";

const STATUSES: DebtStatus[] = ["open", "partially_settled", "settled", "written_off", "superseded"];

export function moneyText(money: { amount: string; currency: string }): string {
  return `${money.currency} ${formatAmount(money.amount)?.text ?? "?"}`;
}

/**
 * The current user's own debts in the workspace (or one group), newest first,
 * each linking to its ledger. The API lists only debts the caller is a party to.
 */
export function DebtList({ groupId, round = 0 }: { groupId?: string; round?: number }) {
  const { workspace } = useWorkspace();
  const account = useAccount();
  const [role, setRole] = useState<Role>("");
  const [status, setStatus] = useState<DebtStatus | "">("");

  const query = new URLSearchParams({ limit: String(DEBT_LIMIT) });
  if (role) query.set("role", role);
  if (status) query.set("status", status);
  if (groupId) query.set("group_id", groupId);
  const list = useCursorList<Debt>(`/workspaces/${workspace.id}/debts?${query}`, round);
  const { load, items } = list;
  // Group names for the workspace-wide list; a group page already says which group.
  const groups = useAllPages<Group>(groupId ? null : `/workspaces/${workspace.id}/groups`);
  const groupName = (id: string) =>
    groups.load.state === "ready" ? groups.load.data.find((g) => g.id === id)?.name : undefined;

  const name = (person: Person) =>
    person.id === account.id ? "You" : (person.display_name ?? "Former member");
  /** The same person after a verb: "paid you", not "paid You". */
  const whom = (person: Person) => (person.id === account.id ? "you" : name(person));

  return (
    <section className="stack">
      <div className="row">
        <label>
          Side
          <select value={role} onChange={(event) => setRole(event.target.value as Role)}>
            <option value="">Both</option>
            <option value="debtor">I owe</option>
            <option value="creditor">Owed to me</option>
          </select>
        </label>
        <label>
          Status
          <select value={status} onChange={(event) => setStatus(event.target.value as DebtStatus | "")}>
            <option value="">Any (not replaced)</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {DEBT_STATUS_LABEL[s]}
              </option>
            ))}
          </select>
        </label>
      </div>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && items.length === 0 && <p className="muted">No debts here.</p>}
      {items.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Date</th>
              <th>Debt</th>
              <th>Still owed</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {items.map((debt) => {
              const where = groupId ? null : groupName(debt.group_id);
              return (
                <tr key={debt.id}>
                  <td>{localDate(debt.created_at)}</td>
                  <td>
                    <Link href={`/workspaces/${workspace.id}/debts/${debt.id}`}>
                      {name(debt.debtor)} {debt.debtor.id === account.id ? "owe" : "owes"} {whom(debt.creditor)}
                    </Link>
                    <span className="muted">
                      {" "}
                      for {debt.expense_title ?? "an expense"}
                      {where ? ` in ${where}` : ""}
                    </span>
                  </td>
                  <td>
                    {moneyText(debt.outstanding)}
                    {debt.outstanding.amount !== debt.current.amount && (
                      <span className="muted"> of {moneyText(debt.current)}</span>
                    )}
                  </td>
                  <td>{DEBT_STATUS_LABEL[debt.status] ?? debt.status}</td>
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
