/**
 * Reading one debt and one payment: who owes whom, what each ledger entry and
 * status change means, and whether the Owner may write the debt off. Pure, so
 * every rule is tested without a screen. The server still decides.
 */

import type { DebtDetail, DebtStatus, LedgerEntry } from "../api/debts";
import type { PersonRef } from "../api/expenses";
import type { SettlementChange, SettlementStatus } from "../api/settlements";
import type { GroupWorkspace } from "../api/workspaces";
import { minorUnits } from "./settleUp";

const ZERO = BigInt(0);

/**
 * The label for a value the server sent, or the fallback. Only the map's own
 * keys count, so a value such as "constructor" can't pick up an inherited one.
 */
export function labelFor(labels: Record<string, string>, value: string, fallback: string): string {
  return Object.prototype.hasOwnProperty.call(labels, value) ? labels[value] : fallback;
}

export const DEBT_STATUS_LABELS: Record<DebtStatus, string> = {
  open: "Open",
  partially_settled: "Partly paid",
  settled: "Settled",
  superseded: "Replaced by an edit",
  written_off: "Written off",
};

const ENTRY_LABELS: Record<LedgerEntry["entry_type"], string> = {
  origination: "Debt created",
  settlement: "Payment",
  supersede: "Replaced by an edit",
  write_off: "Written off",
};

/** What one ledger entry was, in words. */
export function entryLabel(entry: Pick<LedgerEntry, "entry_type">): string {
  return labelFor(ENTRY_LABELS, entry.entry_type, "Change");
}

const STATUS_WORDS: Record<SettlementStatus, string> = {
  pending: "Recorded, waiting for confirmation",
  completed: "Completed",
  rejected: "Rejected",
  cancelled: "Cancelled",
};

/** One step in a payment's history, in words. */
export function changeLabel(change: Pick<SettlementChange, "from_status" | "to_status">): string {
  if (change.from_status === null) {
    return change.to_status === "completed"
      ? "Recorded and completed"
      : labelFor(STATUS_WORDS, change.to_status, "Recorded");
  }
  return labelFor(STATUS_WORDS, change.to_status, "Changed");
}

/**
 * Who owes whom on a debt, from the signed-in person's side: "You owe Sana",
 * "Sana owes you" or "Sana owes Bilal".
 */
export function debtHeadline(
  debt: { debtor: PersonRef; creditor: PersonRef },
  me: string | null,
  fallback = "Former member",
): string {
  const name = (person: PersonRef) => person.display_name ?? fallback;
  if (debt.debtor.id === me) return `You owe ${name(debt.creditor)}`;
  if (debt.creditor.id === me) return `${name(debt.debtor)} owes you`;
  return `${name(debt.debtor)} owes ${name(debt.creditor)}`;
}

export type WriteOff =
  /** The button isn't shown at all: not the Owner, the Owner's own debt, or a closed debt. */
  | { kind: "hidden" }
  /** Shown as not possible yet, with why. */
  | { kind: "blocked"; reason: string }
  | { kind: "allowed" };

/**
 * Whether the signed-in person may write this debt off: only the workspace
 * Owner, never on a debt the Owner owes, only while something is still owed,
 * not in an archived workspace or group, and not while a payment on it waits
 * for an answer. A group that couldn't be read is left to the server.
 */
export function writeOffState(
  workspace: { status: string; role: GroupWorkspace["role"] },
  debt: Pick<DebtDetail, "debtor" | "status" | "outstanding" | "settlements">,
  me: string | null,
  group: { status: string } | null = null,
): WriteOff {
  if (me === null || workspace.role !== "owner" || debt.debtor.id === me) {
    return { kind: "hidden" };
  }
  if (debt.status !== "open" && debt.status !== "partially_settled") return { kind: "hidden" };
  const outstanding = minorUnits(debt.outstanding.amount, debt.outstanding.currency);
  if (outstanding === null || outstanding <= ZERO) return { kind: "hidden" };
  if (workspace.status !== "active") {
    return { kind: "blocked", reason: "This workspace is archived, so debts can't be written off." };
  }
  if (group !== null && group.status !== "active") {
    return { kind: "blocked", reason: "This group is archived, so debts can't be written off." };
  }
  if (debt.settlements.some((payment) => payment.status === "pending")) {
    return {
      kind: "blocked",
      reason:
        "A payment on this debt is waiting for an answer. It has to be confirmed, rejected or cancelled before the debt can be written off.",
    };
  }
  return { kind: "allowed" };
}
