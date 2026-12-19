import type { DebtStatus, LedgerEntry, SettlementMethod, SettlementStatus, WorkspaceRole } from "./types";

export const ROLE_LABEL: Record<WorkspaceRole, string> = {
  owner: "Owner",
  admin: "Admin",
  member: "Member",
  viewer: "Viewer",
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
