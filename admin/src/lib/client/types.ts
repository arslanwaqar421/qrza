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

export type GrantableRole = Exclude<WorkspaceRole, "owner">;

export interface Invitation {
  id: string;
  kind: "email" | "link";
  email: string | null;
  role: GrantableRole;
  max_uses: number | null;
  use_count: number;
  status: "pending" | "accepted" | "rejected" | "revoked" | "expired" | "exhausted";
  expires_at: string;
  created_by: string;
  created_at: string;
}

export interface CreatedInvitation extends Invitation {
  /** Shown once, when the invitation is created. Never stored. */
  token: string;
}

export interface Group {
  id: string;
  name: string;
  description: string | null;
  status: "active" | "archived";
  created_by: string;
  archived_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  /** True when the current user may rename, archive and change participants. */
  is_manager: boolean;
}

export interface Participant {
  user_id: string;
  display_name: string;
  role: "manager" | "member" | "viewer" | "external";
  status: "active" | "left" | "removed";
  joined_at: string;
}

export interface Balance {
  user_id: string;
  display_name: string | null;
  /** Signed decimal: positive when the person is owed, negative when they owe. */
  net: string;
}

export interface GroupBalances {
  currency: string;
  items: Balance[];
}

export interface Category {
  id: string;
  name: string;
  icon: string;
  color: string;
  system: boolean;
}
