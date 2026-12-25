/**
 * Invitations to one group for someone outside its workspace: sending them, and
 * answering one from its mail. The token goes in a POST body only, never in a URL,
 * and only to the invitee's mailbox: the app that sends it never sees it.
 */

import { session } from "../auth/session";
import { request, segment } from "./http";
import { allPages } from "./paging";

export type GroupInvitationPreview = {
  group_name: string;
  workspace_name: string;
  inviter_name: string;
  expires_at: string;
};

/** An invitation as the group's managers see it. */
export type GroupInvitation = {
  id: string;
  email: string;
  status: "pending" | "accepted" | "rejected" | "revoked" | "expired";
  expires_at: string;
};

export type JoinedGroup = { workspace_id: string; group_id: string };

const invitationsOf = (workspaceId: string, groupId: string) =>
  `/workspaces/${segment(workspaceId)}/groups/${segment(groupId)}/invitations`;

/** The group's invitations still waiting for an answer; only its managers may ask. */
export async function listPendingGroupInvitations(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
): Promise<GroupInvitation[]> {
  const found = await allPages<GroupInvitation>(invitationsOf(workspaceId, groupId), signal);
  return found.filter((invitation) => invitation.status === "pending");
}

/** Mail someone an invitation to this one group. */
export function inviteToGroup(
  workspaceId: string,
  groupId: string,
  email: string,
): Promise<GroupInvitation> {
  return session.authorized<GroupInvitation>(invitationsOf(workspaceId, groupId), {
    method: "POST",
    body: { email },
  });
}

/** Withdraw an invitation that hasn't been answered. */
export function revokeGroupInvitation(
  workspaceId: string,
  groupId: string,
  invitationId: string,
): Promise<void> {
  return session.authorized<void>(
    `${invitationsOf(workspaceId, groupId)}/${segment(invitationId)}`,
    { method: "DELETE" },
  );
}

/** What the invitation is for, while it can still be answered. No sign-in needed. */
export function previewGroupInvitation(
  token: string,
  signal?: AbortSignal,
): Promise<GroupInvitationPreview> {
  return request<GroupInvitationPreview>("/group-invitations/preview", {
    method: "POST",
    body: { token },
    signal,
  });
}

/** Join the group, as the signed-in person (whose verified email it was sent to). */
export function acceptGroupInvitation(token: string): Promise<JoinedGroup> {
  return session.authorized<JoinedGroup>("/group-invitations/accept", {
    method: "POST",
    body: { token },
  });
}

/** Turn the invitation down; it can't be used again. */
export function rejectGroupInvitation(token: string): Promise<void> {
  return session.authorized<void>("/group-invitations/reject", {
    method: "POST",
    body: { token },
  });
}

/** A preview with the fields the screen shows, so an odd answer isn't shown. */
export function isPreview(value: unknown): value is GroupInvitationPreview {
  if (typeof value !== "object" || value === null) return false;
  const preview = value as Partial<GroupInvitationPreview>;
  return (
    typeof preview.group_name === "string" &&
    typeof preview.workspace_name === "string" &&
    typeof preview.inviter_name === "string" &&
    typeof preview.expires_at === "string"
  );
}
