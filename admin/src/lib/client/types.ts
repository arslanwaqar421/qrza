/** Response bodies of the QRZA API (API Specification), as the admin uses them. */

export type WorkspaceRole = "owner" | "admin" | "member" | "viewer";
export type SettlementPolicy = "automatic" | "recipient_confirmation";

export interface Workspace {
  id: string;
  type: "personal" | "organization";
  name: string;
  description: string | null;
  base_currency: string;
  settlement_policy: SettlementPolicy;
  status: "active" | "archived";
  archived_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  role: WorkspaceRole;
}

export interface Page<T> {
  items: T[];
  next_offset: number | null;
}

export interface Member {
  id: string;
  display_name: string;
  role: WorkspaceRole;
  status: "active" | "left" | "removed";
  joined_at: string;
}
