/**
 * The groups the signed-in person is a guest of: in them, but not a member of
 * their workspaces. The API tells a guest nothing about the workspace itself,
 * so what a group's screens need of it (currency, settlement policy, whether
 * it is archived) comes with the shared group.
 */

import { ApiError } from "./errors";
import { allPages } from "./paging";
import { getWorkspace, type GroupWorkspace, type SettlementPolicy } from "./workspaces";

export type SharedGroup = {
  workspace_id: string;
  workspace_name: string;
  workspace_status: "active" | "archived";
  currency: string;
  settlement_policy: SettlementPolicy;
  group_id: string;
  group_name: string;
  group_status: "active" | "archived";
  /** The name of the person who shared it. */
  shared_by: string;
  joined_at: string;
  /** Signed decimal text: positive when the person is owed, negative when they owe. */
  net: string;
};

/** Every group shared with the signed-in person, last joined first. */
export function listSharedGroups(signal?: AbortSignal): Promise<SharedGroup[]> {
  return allPages<SharedGroup>("/me/shared-groups", signal);
}

/** The groups of one workspace the signed-in person is a guest of. */
export async function sharedGroupsIn(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<SharedGroup[]> {
  return (await listSharedGroups(signal)).filter((group) => group.workspace_id === workspaceId);
}

/**
 * What a group's screens need of its workspace, for a member and for a guest,
 * who can't open the workspace: theirs comes from a group shared with them. Fails
 * as the workspace did when nothing there is shared with them either.
 */
export async function getGroupWorkspace(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<GroupWorkspace> {
  try {
    return await getWorkspace(workspaceId, signal);
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 404) throw error;
    const [shared] = await sharedGroupsIn(workspaceId, signal);
    if (!shared) throw error;
    return {
      id: shared.workspace_id,
      name: shared.workspace_name,
      base_currency: shared.currency,
      settlement_policy: shared.settlement_policy,
      status: shared.workspace_status,
      role: "external",
    };
  }
}

/** Someone who is in the group but not in its workspace. */
export function isGuest(workspace: Pick<GroupWorkspace, "role">): boolean {
  return workspace.role === "external";
}

