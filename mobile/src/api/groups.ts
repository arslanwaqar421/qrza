/** Groups inside a workspace, called as the signed-in user. */

import { session } from "../auth/session";
import { ApiError } from "./errors";
import { segment } from "./http";
import { allPages } from "./paging";
import { getGroupWorkspace, sharedGroupsIn } from "./sharedGroups";
import type { GroupWorkspace, Workspace } from "./workspaces";

export type Group = {
  id: string;
  name: string;
  description: string | null;
  /** The group's picture, null for none. */
  image_id?: string | null;
  status: "active" | "archived";
  created_by: string;
  archived_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  /** Whether the signed-in person manages this group. */
  is_manager: boolean;
};

export type NewGroup = { name: string; description: string | null };
export type GroupChanges = Partial<NewGroup>;

export const GROUP_NAME_MAX = 80;
export const GROUP_DESCRIPTION_MAX = 500;

const groupsOf = (workspaceId: string) => `/workspaces/${segment(workspaceId)}/groups`;
const groupPath = (workspaceId: string, groupId: string) =>
  `${groupsOf(workspaceId)}/${segment(groupId)}`;

/** The groups the signed-in person is in. */
export function listGroups(workspaceId: string, signal?: AbortSignal): Promise<Group[]> {
  return allPages<Group>(groupsOf(workspaceId), signal);
}

export function getGroup(workspaceId: string, groupId: string, signal?: AbortSignal) {
  return session.authorized<Group>(groupPath(workspaceId, groupId), { signal });
}

/** What names a group and says whether it can still change. */
export type GroupName = Pick<Group, "id" | "name" | "status">;

/** The person's groups in a workspace; for a guest there, the ones shared with them. */
export async function listGroupNames(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<GroupName[]> {
  try {
    return await listGroups(workspaceId, signal);
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 404) throw error;
    return (await sharedGroupsIn(workspaceId, signal)).map((group) => ({
      id: group.group_id,
      name: group.group_name,
      status: group.group_status,
    }));
  }
}

/** A group with the workspace it belongs to, which decides what can be done with it. */
export async function loadGroupWithWorkspace(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
): Promise<{ workspace: GroupWorkspace; group: Group }> {
  const [workspace, group] = await Promise.all([
    getGroupWorkspace(workspaceId, signal),
    getGroup(workspaceId, groupId, signal),
  ]);
  return { workspace, group };
}

export function createGroup(workspaceId: string, body: NewGroup): Promise<Group> {
  return session.authorized<Group>(groupsOf(workspaceId), { method: "POST", body });
}

export function updateGroup(
  workspaceId: string,
  groupId: string,
  changes: GroupChanges,
): Promise<Group> {
  return session.authorized<Group>(groupPath(workspaceId, groupId), {
    method: "PATCH",
    body: changes,
  });
}

export function archiveGroup(workspaceId: string, groupId: string): Promise<Group> {
  return session.authorized<Group>(`${groupPath(workspaceId, groupId)}/archive`, {
    method: "POST",
  });
}

export function restoreGroup(workspaceId: string, groupId: string): Promise<Group> {
  return session.authorized<Group>(`${groupPath(workspaceId, groupId)}/restore`, {
    method: "POST",
  });
}

// What to offer; the server still decides.

/** Owners, Admins and Members can start groups; Viewers only read. */
export function canCreateGroup(workspace: Workspace): boolean {
  return workspace.status === "active" && workspace.role !== "viewer";
}

/** A manager who is still a contributor in an active workspace and group. */
export function canManageGroup(
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Group,
): boolean {
  return (
    group.is_manager &&
    group.status === "active" &&
    workspace.status === "active" &&
    workspace.role !== "viewer"
  );
}

/**
 * Who may invite someone from outside the workspace to the group: its managers,
 * in an organization's workspace and in a personal one alike.
 */
export const canInviteToGroup = canManageGroup;

/** A manager who is still a contributor can bring an archived group back. */
export function canRestoreGroup(
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Group,
): boolean {
  return (
    group.is_manager &&
    group.status === "archived" &&
    workspace.status === "active" &&
    workspace.role !== "viewer"
  );
}

/** Only the fields that differ from what the API sent. */
export function groupChangesFrom(
  group: Group,
  form: { name: string; description: string },
): GroupChanges {
  const changes: GroupChanges = {};
  const name = form.name.trim();
  const description = form.description.trim();
  if (name !== group.name) changes.name = name;
  if (description !== (group.description ?? "")) changes.description = description || null;
  return changes;
}
