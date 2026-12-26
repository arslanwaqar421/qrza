/** /api/v1/workspaces, called as the signed-in user. */

import { session } from "../auth/session";
import { segment } from "./http";
import { allPages } from "./paging";

export type Role = "owner" | "admin" | "member" | "viewer";
export type SettlementPolicy = "automatic" | "recipient_confirmation";

export type Workspace = {
  id: string;
  type: "personal" | "organization";
  name: string;
  description: string | null;
  /** The logo, null for none. */
  logo_id?: string | null;
  base_currency: string;
  settlement_policy: SettlementPolicy;
  status: "active" | "archived";
  archived_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  role: Role;
  /** True once the workspace has an expense: base_currency can no longer change. */
  currency_locked: boolean;
};

/**
 * What a group's screens use of its workspace. "external" is a guest: someone in
 * the group who isn't a member of the workspace (see sharedGroups.ts), and isn't told
 * its type.
 */
export type GroupWorkspace = Pick<
  Workspace,
  "id" | "name" | "base_currency" | "settlement_policy" | "status"
> & { type?: Workspace["type"]; role: Role | "external" };

/** The API's supported currencies, Pakistani rupee first. */
export const CURRENCIES = [
  "PKR",
  "USD",
  "EUR",
  "GBP",
  "AED",
  "SAR",
  "QAR",
  "CAD",
  "AUD",
  "INR",
  "JPY",
] as const;

export const WORKSPACE_NAME_MAX = 80;
export const WORKSPACE_DESCRIPTION_MAX = 500;

export type NewWorkspace = {
  name: string;
  description?: string | null;
  base_currency: string;
  settlement_policy: SettlementPolicy;
};

/** PATCH {ws}: name and description. */
export type DetailChanges = Partial<Pick<NewWorkspace, "name" | "description">>;

/** PATCH {ws}/settings: base currency (until locked) and settlement policy. */
export type SettingChanges = Partial<Pick<NewWorkspace, "base_currency" | "settlement_policy">>;

/** Every workspace the signed-in person is in, the personal one first. */
export function listWorkspaces(signal?: AbortSignal): Promise<Workspace[]> {
  return allPages<Workspace>("/workspaces", signal);
}

export function getWorkspace(id: string, signal?: AbortSignal): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}`, { signal });
}

export function createWorkspace(body: NewWorkspace): Promise<Workspace> {
  return session.authorized<Workspace>("/workspaces", { method: "POST", body });
}

export function updateWorkspace(id: string, changes: DetailChanges): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}`, {
    method: "PATCH",
    body: changes,
  });
}

/**
 * A settlement policy change applies to payments recorded afterwards; the base
 * currency changes only until the first expense (409 currency_locked after).
 */
export function updateSettings(id: string, changes: SettingChanges): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}/settings`, {
    method: "PATCH",
    body: changes,
  });
}

export function archiveWorkspace(id: string): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}/archive`, { method: "POST" });
}

export function restoreWorkspace(id: string): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}/restore`, { method: "POST" });
}

export const ROLE_LABELS: Record<Role, string> = {
  owner: "Owner",
  admin: "Admin",
  member: "Member",
  viewer: "Viewer",
};

export function canEditWorkspace(workspace: Workspace): boolean {
  return workspace.status === "active" && (workspace.role === "owner" || workspace.role === "admin");
}

export function canArchiveWorkspace(workspace: Workspace): boolean {
  return (
    workspace.status === "active" && workspace.type === "organization" && workspace.role === "owner"
  );
}

export function canRestoreWorkspace(workspace: Workspace): boolean {
  return (
    workspace.status === "archived" && workspace.type === "organization" && workspace.role === "owner"
  );
}
