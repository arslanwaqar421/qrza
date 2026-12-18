/** Groups inside a workspace, called as the signed-in user. */

import { session } from "../auth/session";
import { segment } from "./http";
import { getWorkspace, type Page, type Workspace } from "./workspaces";

export type Group = {
  id: string;
  name: string;
  description: string | null;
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

const PAGE_LIMIT = 200;
const MAX_PAGES = 10;

const groupsOf = (workspaceId: string) => `/workspaces/${segment(workspaceId)}/groups`;
const groupPath = (workspaceId: string, groupId: string) =>
  `${groupsOf(workspaceId)}/${segment(groupId)}`;

/** The groups the signed-in person is in. */
export async function listGroups(workspaceId: string, signal?: AbortSignal): Promise<Group[]> {
  const found: Group[] = [];
  let offset: number | null = 0;
  for (let page = 0; page < MAX_PAGES && offset !== null; page += 1) {
    const result: Page<Group> = await session.authorized<Page<Group>>(groupsOf(workspaceId), {
      query: { limit: PAGE_LIMIT, offset },
      signal,
    });
    found.push(...result.items);
    offset = result.next_offset;
  }
  return found;
}

export function getGroup(workspaceId: string, groupId: string, signal?: AbortSignal) {
  return session.authorized<Group>(groupPath(workspaceId, groupId), { signal });
}

/** A group with the workspace it belongs to, which decides what can be done with it. */
export async function loadGroupWithWorkspace(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
): Promise<{ workspace: Workspace; group: Group }> {
  const [workspace, group] = await Promise.all([
    getWorkspace(workspaceId, signal),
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

// What to offer; the server still decides.

/** Owners, Admins and Members can start groups; Viewers only read. */
export function canCreateGroup(workspace: Workspace): boolean {
  return workspace.status === "active" && workspace.role !== "viewer";
}

/** A manager who is still a contributor in an active workspace and group. */
export function canManageGroup(workspace: Workspace, group: Group): boolean {
  return (
    group.is_manager &&
    group.status === "active" &&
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
