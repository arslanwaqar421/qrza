import type { SettlementMethod, SettlementStatus, WorkspaceRole } from "./types";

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
