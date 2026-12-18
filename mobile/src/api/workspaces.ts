/** /api/v1/workspaces, called as the signed-in user. */

import { session } from "../auth/session";
import { segment } from "./http";

export type Role = "owner" | "admin" | "member" | "viewer";
export type SettlementPolicy = "automatic" | "recipient_confirmation";

export type Workspace = {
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
  role: Role;
};

export type Page<T> = { items: T[]; next_offset: number | null };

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

export type WorkspaceChanges = Partial<NewWorkspace>;

/** The API's largest page; more workspaces than this per person is not expected. */
const LIST_LIMIT = 200;

export async function listWorkspaces(signal?: AbortSignal): Promise<Workspace[]> {
  const page = await session.authorized<Page<Workspace>>("/workspaces", {
    query: { limit: LIST_LIMIT },
    signal,
  });
  return page.items;
}

export function getWorkspace(id: string, signal?: AbortSignal): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}`, { signal });
}

export function createWorkspace(body: NewWorkspace): Promise<Workspace> {
  return session.authorized<Workspace>("/workspaces", { method: "POST", body });
}

export function updateWorkspace(id: string, changes: WorkspaceChanges): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}`, {
    method: "PATCH",
    body: changes,
  });
}

export function archiveWorkspace(id: string): Promise<Workspace> {
  return session.authorized<Workspace>(`/workspaces/${segment(id)}/archive`, { method: "POST" });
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
