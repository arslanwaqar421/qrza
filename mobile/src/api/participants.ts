/** The people in a group and what they owe or are owed, as the signed-in user. */

import { session } from "../auth/session";
import { segment } from "./http";
import { allPages } from "./paging";

export type GroupRole = "manager" | "member" | "viewer" | "external";

export type Participant = {
  user_id: string;
  display_name: string;
  /** Their profile picture, null for none. */
  avatar_id?: string | null;
  role: GroupRole;
  status: "active" | "left" | "removed";
  joined_at: string;
};

export type Balance = {
  user_id: string;
  display_name: string | null;
  /** Signed decimal text: positive when owed, negative when they owe. */
  net: string;
};

export type GroupBalances = { currency: string; items: Balance[] };

const groupPath = (workspaceId: string, groupId: string) =>
  `/workspaces/${segment(workspaceId)}/groups/${segment(groupId)}`;

export async function listParticipants(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
): Promise<Participant[]> {
  const found = await allPages<Participant>(
    `${groupPath(workspaceId, groupId)}/participants`,
    signal,
  );
  return found.filter((participant) => participant.status === "active");
}

export function addParticipant(
  workspaceId: string,
  groupId: string,
  userId: string,
): Promise<Participant> {
  return session.authorized<Participant>(`${groupPath(workspaceId, groupId)}/participants`, {
    method: "POST",
    body: { user_id: userId },
  });
}

export function removeParticipant(
  workspaceId: string,
  groupId: string,
  userId: string,
): Promise<void> {
  return session.authorized<void>(
    `${groupPath(workspaceId, groupId)}/participants/${segment(userId)}`,
    { method: "DELETE" },
  );
}

export function leaveGroup(workspaceId: string, groupId: string): Promise<void> {
  return session.authorized<void>(`${groupPath(workspaceId, groupId)}/leave`, { method: "POST" });
}

export function groupBalances(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
): Promise<GroupBalances> {
  return session.authorized<GroupBalances>(`${groupPath(workspaceId, groupId)}/balances`, {
    signal,
  });
}

export const GROUP_ROLE_LABELS: Record<GroupRole, string> = {
  manager: "Manager",
  member: "Member",
  viewer: "Viewer",
  external: "Guest",
};

/** Whose initials or picture to show, by their id. */
export function faces(participants: readonly Participant[]) {
  const byId = new Map(participants.map((participant) => [participant.user_id, participant]));
  return (userId: string): { fullName: string; avatarId?: string | null } => ({
    fullName: byId.get(userId)?.display_name ?? "",
    avatarId: byId.get(userId)?.avatar_id,
  });
}
