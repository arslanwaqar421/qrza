import type {
  DebtStatus,
  LedgerEntry,
  RecurringRule,
  RecurringStatus,
  SettlementMethod,
  SettlementStatus,
  WorkspaceAccess,
} from "./types";

export const ROLE_LABEL: Record<WorkspaceAccess, string> = {
  owner: "Owner",
  admin: "Admin",
  member: "Member",
  viewer: "Viewer",
  external: "Guest",
};

export const SETTLEMENT_METHOD_LABEL: Record<SettlementMethod, string> = {
  bank_transfer: "Bank transfer",
  jazzcash: "JazzCash",
  easypaisa: "Easypaisa",
  sadapay: "SadaPay",
  nayapay: "NayaPay",
  cash: "Cash",
  other: "Other",
};

export const SETTLEMENT_STATUS_LABEL: Record<SettlementStatus, string> = {
  pending: "Waiting for confirmation",
  completed: "Completed",
  rejected: "Rejected",
  cancelled: "Cancelled",
};

export const DEBT_STATUS_LABEL: Record<DebtStatus, string> = {
  open: "Open",
  partially_settled: "Partly paid",
  settled: "Settled",
  superseded: "Replaced by an edit",
  written_off: "Written off",
};

export const LEDGER_ENTRY_LABEL: Record<LedgerEntry["entry_type"], string> = {
  origination: "Debt created",
  settlement: "Payment",
  supersede: "Replaced by an edit",
  write_off: "Written off",
};

/** The "Repeat" choices of a recurring or scheduled expense, in the order offered. */
export const RECURRING_RULE_LABEL: Record<RecurringRule, string> = {
  once: "Once on a later date",
  daily: "Daily",
  weekly: "Weekly",
  monthly: "Monthly",
  yearly: "Yearly",
};

export const RECURRING_STATUS_LABEL: Record<RecurringStatus, string> = {
  active: "Active",
  paused: "Paused",
  ended: "Ended",
};

const PERIOD: Record<Exclude<RecurringRule, "once">, string> = {
  daily: "day",
  weekly: "week",
  monthly: "month",
  yearly: "year",
};

/** A schedule in words: "Once", "Every month", "Every 2 weeks". */
export function scheduleText(rule: RecurringRule, interval: number): string {
  if (rule === "once") return "Once";
  return interval === 1 ? `Every ${PERIOD[rule]}` : `Every ${interval} ${PERIOD[rule]}s`;
}

/** Why the scheduler could not add an occurrence (backend recurring scheduler). */
const RECURRING_FAILURE: Record<string, string> = {
  creator_left: "the person who created it is no longer in the workspace",
  creator_inactive: "the person who created it no longer has an active account",
  creator_no_access: "the person who created it can no longer add expenses to this group",
  group_archived: "the group was archived",
  workspace_archived: "the workspace was archived",
  invalid_expense: "its details are no longer valid, for example someone on it left the group",
  invalid_template: "its details are no longer valid",
  retries_exhausted: "the service kept failing",
};

export function recurringFailureText(code: string): string {
  const reason = Object.hasOwn(RECURRING_FAILURE, code) ? RECURRING_FAILURE[code] : null;
  return reason
    ? `The last attempt could not be added: ${reason}.`
    : "The last attempt could not be added. Check its details.";
}
