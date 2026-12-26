"use client";

import { allPages } from "./all-pages";
import { api, ApiError } from "./api";
import type { SharedGroup, Workspace } from "./types";

export const SHARED_GROUPS = "/me/shared-groups";

/** A workspace as the current user may see it; ``shared`` lists a guest's groups in it, null for a member. */
export interface WorkspaceEntry {
  workspace: Workspace;
  shared: SharedGroup[] | null;
}

/**
 * What a group's pages need of its workspace, for a guest. The API tells a guest
 * its name, currency, settlement policy and status, with the group; the rest is
 * filled in as what a guest can do about it: nothing.
 */
function workspaceForGuest(shared: SharedGroup): Workspace {
  return {
    id: shared.workspace_id,
    type: "organization",
    name: shared.workspace_name,
    description: null,
    base_currency: shared.currency,
    settlement_policy: shared.settlement_policy,
    oversight_enabled: false,
    status: shared.workspace_status,
    archived_at: null,
    version: 0,
    created_at: shared.joined_at,
    updated_at: shared.joined_at,
    role: "external",
    currency_locked: true,
  };
}

/**
 * GET a workspace; where the API says there is none, look for groups in it that
 * are shared with the current user, who is then a guest there. Fails as the
 * workspace did when there are none.
 */
export async function readWorkspace(path: string): Promise<WorkspaceEntry> {
  try {
    return { workspace: await api<Workspace>(path), shared: null };
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 404) throw error;
    const id = path.slice(path.lastIndexOf("/") + 1);
    const shared = (await allPages<SharedGroup>(SHARED_GROUPS)).filter((group) => group.workspace_id === id);
    if (shared.length === 0) throw error;
    return { workspace: workspaceForGuest(shared[0]), shared };
  }
}
