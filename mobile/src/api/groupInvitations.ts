/**
 * Answering an invitation to one group, sent by mail to someone outside the
 * workspace. The token goes in a POST body only, never in a URL.
 */

import { session } from "../auth/session";
import { request } from "./http";

export type GroupInvitationPreview = {
  group_name: string;
  workspace_name: string;
  inviter_name: string;
  expires_at: string;
};

export type JoinedGroup = { workspace_id: string; group_id: string };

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
