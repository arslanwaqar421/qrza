/** Workspace members and invitations, called as the signed-in user. */

import { session } from "../auth/session";
import { request, segment } from "./http";
import { allPages } from "./paging";
import type { Role, Workspace } from "./workspaces";

export type GrantableRole = Exclude<Role, "owner">;

export type Member = {
  id: string;
  display_name: string;
  /** Their profile picture, null for none. */
  avatar_id?: string | null;
  role: Role;
  status: "active" | "left" | "removed";
  joined_at: string;
};

export type InvitationStatus =
  | "pending"
  | "accepted"
  | "rejected"
  | "revoked"
  | "expired"
  | "exhausted";

export type Invitation = {
  id: string;
  kind: "email" | "link";
  email: string | null;
  role: GrantableRole;
  max_uses: number | null;
  use_count: number;
  status: InvitationStatus;
  expires_at: string;
  created_by: string;
  created_at: string;
};

/** Only the create call returns the code, once. */
export type CreatedInvitation = Invitation & { token: string };

export type NewInvitation = {
  kind: "email";
  email: string;
  role: GrantableRole;
  expires_in_days: number;
};

/** A shareable link: anyone with its token joins until it expires or is used up. */
export type NewInvitationLink = { role: GrantableRole; expires_in_days: number; max_uses?: number };

/** What the holder of an invitation sees before joining. */
export type InvitationPreview = {
  workspace_name: string;
  inviter_name: string;
  role: GrantableRole;
  kind: "email" | "link";
  expires_at: string;
};

const base = (workspaceId: string) => `/workspaces/${segment(workspaceId)}`;

export async function listMembers(workspaceId: string, signal?: AbortSignal): Promise<Member[]> {
  const members = await allPages<Member>(`${base(workspaceId)}/members`, signal);
  // The API lists only active members; this is a cheap guard.
  return members.filter((member) => member.status === "active");
}

/** One person in the people picker (GET {ws}/directory): active members only. */
export type DirectoryEntry = {
  id: string;
  display_name: string;
  role: Role;
  avatar_id?: string | null;
};

/** The API's longest name search; a display name is at most 80 characters. */
export const DIRECTORY_SEARCH_MAX = 80;

/** The workspace's people picker; `search` matches part of a name. */
export function listDirectory(
  workspaceId: string,
  search?: string,
  signal?: AbortSignal,
): Promise<DirectoryEntry[]> {
  const q = search?.trim() || undefined;
  return allPages<DirectoryEntry>(`${base(workspaceId)}/directory`, signal, { q });
}

export function changeMemberRole(
  workspaceId: string,
  userId: string,
  role: GrantableRole,
): Promise<Member> {
  return session.authorized<Member>(`${base(workspaceId)}/members/${segment(userId)}`, {
    method: "PATCH",
    body: { role },
  });
}

export function removeMember(workspaceId: string, userId: string): Promise<void> {
  return session.authorized<void>(`${base(workspaceId)}/members/${segment(userId)}`, {
    method: "DELETE",
  });
}

export function leaveWorkspace(workspaceId: string): Promise<void> {
  return session.authorized<void>(`${base(workspaceId)}/leave`, { method: "POST" });
}

export async function listInvitations(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<Invitation[]> {
  const page = await session.authorized<{ items: Invitation[] }>(
    `${base(workspaceId)}/invitations`,
    { signal },
  );
  return page.items;
}

export function createInvitation(
  workspaceId: string,
  body: NewInvitation,
): Promise<CreatedInvitation> {
  return session.authorized<CreatedInvitation>(`${base(workspaceId)}/invitations`, {
    method: "POST",
    body,
  });
}

export function createInvitationLink(
  workspaceId: string,
  body: NewInvitationLink,
): Promise<CreatedInvitation> {
  return session.authorized<CreatedInvitation>(`${base(workspaceId)}/invitation-links`, {
    method: "POST",
    body,
  });
}

export function revokeInvitation(workspaceId: string, invitationId: string): Promise<Invitation> {
  return session.authorized<Invitation>(
    `${base(workspaceId)}/invitations/${segment(invitationId)}/revoke`,
    { method: "POST" },
  );
}

/** What an invitation is for, while it can still be used. No sign-in needed; the token goes in the body. */
export function previewInvitation(token: string, signal?: AbortSignal): Promise<InvitationPreview> {
  return request<InvitationPreview>("/invitations/preview", {
    method: "POST",
    body: { token },
    signal,
  });
}

/** A preview with the fields the screen shows, so an odd answer isn't shown. */
export function isInvitationPreview(value: unknown): value is InvitationPreview {
  if (typeof value !== "object" || value === null) return false;
  const preview = value as Partial<InvitationPreview>;
  return (
    typeof preview.workspace_name === "string" &&
    typeof preview.inviter_name === "string" &&
    typeof preview.expires_at === "string" &&
    (preview.kind === "email" || preview.kind === "link") &&
    (preview.role === "admin" || preview.role === "member" || preview.role === "viewer")
  );
}

/** Decline: an email invitation can't be used after; a shared link is left as it is. */
export function rejectInvitation(token: string): Promise<void> {
  return session.authorized<void>("/invitations/reject", { method: "POST", body: { token } });
}

export function acceptInvitation(token: string): Promise<Workspace> {
  return session.authorized<Workspace>("/invitations/accept", {
    method: "POST",
    body: { token },
  });
}

// The backend's role matrix, used only to decide what to offer. The server
// still decides, and its refusals are shown as messages.

const ADMIN_MANAGES: readonly GrantableRole[] = ["member", "viewer"];
const OWNER_GRANTS: readonly GrantableRole[] = ["admin", "member", "viewer"];

/** Roles this person may invite people as, or may give another member. */
export function grantableRoles(actor: Role): readonly GrantableRole[] {
  if (actor === "owner") return OWNER_GRANTS;
  if (actor === "admin") return ADMIN_MANAGES;
  return [];
}

/** Whether `actor` may change or remove a member who has `target` role. */
export function canManageMember(actor: Role, target: Role): boolean {
  if (target === "owner") return false;
  return actor === "owner" || (actor === "admin" && target !== "admin");
}

/** Only an active organization workspace takes new members. */
export function takesMembers(workspace: Workspace): boolean {
  return workspace.status === "active" && workspace.type === "organization";
}

export function canInvite(workspace: Workspace): boolean {
  return takesMembers(workspace) && grantableRoles(workspace.role).length > 0;
}

export function canLeave(workspace: Workspace): boolean {
  return (
    workspace.status === "active" &&
    workspace.type === "organization" &&
    workspace.role !== "owner"
  );
}

// An invitation code is 32 random bytes in unpadded base64url: 43 characters.
const CODE_LENGTH = 43;

/**
 * The invitation code inside whatever was pasted (the code alone, or the
 * shared message around it), or null if there is none. The shared message
 * ends with the code, so the last candidate wins.
 */
export function inviteCodeFrom(text: string): string | null {
  if (text.length > 2000) return null;
  const found = text.split(/[^A-Za-z0-9_-]+/).filter((word) => word.length === CODE_LENGTH);
  return found.length > 0 ? found[found.length - 1] : null;
}

export const EXPIRY_OPTIONS = [
  { value: "1", label: "1 day" },
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
] as const;

export type Uses = "1" | "10" | "none";

/** How many people one shared code lets in. */
export const USES_OPTIONS: readonly { value: Uses; label: string }[] = [
  { value: "1", label: "1 person" },
  { value: "10", label: "Up to 10" },
  { value: "none", label: "No limit" },
];

export const INVITATION_STATUS_LABELS: Record<InvitationStatus, string> = {
  pending: "Waiting",
  accepted: "Accepted",
  rejected: "Declined",
  revoked: "Revoked",
  expired: "Expired",
  exhausted: "Used up",
};
