"use client";

import { createContext, useContext } from "react";

import { canRecordExpense } from "./permissions";
import type { CursorPage, Group, Participant } from "./types";
import { useLoad } from "./use-load";
import { useWorkspace } from "./workspace";

export interface GroupState {
  group: Group;
  /** True when the group is read through Owner/Admin oversight (read-only). */
  oversight: boolean;
  /** Query string to add to reads: "?oversight=true" or "". */
  readQuery: string;
  reload: () => void;
}

export const GroupContext = createContext<GroupState | null>(null);

export function useGroup(): GroupState {
  const state = useContext(GroupContext);
  if (!state) throw new Error("useGroup must be used inside a group page");
  return state;
}

/**
 * True when the current user may change the group (never through oversight). A
 * creator demoted to Viewer still shows as a manager, but the server refuses them.
 */
export function useCanManageGroup(): boolean {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  return (
    !oversight &&
    group.is_manager &&
    group.status === "active" &&
    workspace.status === "active" &&
    workspace.role !== "viewer"
  );
}

/** True when the current user may restore the archived group (never through oversight). */
export function useCanRestoreGroup(): boolean {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  return (
    !oversight &&
    group.is_manager &&
    group.status === "archived" &&
    workspace.status === "active" &&
    workspace.role !== "viewer"
  );
}

/** True when the current user may record expenses in the group (never through oversight). */
export function useCanRecordExpense(): boolean {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  return !oversight && group.status === "active" && canRecordExpense(workspace);
}

/**
 * Display names of the group's participants, former ones included, by user id;
 * null until they are read.
 */
export function useParticipantNames(): Map<string, string> | null {
  const { workspace } = useWorkspace();
  const { group, readQuery } = useGroup();
  const query = readQuery ? `${readQuery}&limit=100` : "?limit=100";
  const { load } = useLoad<CursorPage<Participant>>(
    `/workspaces/${workspace.id}/groups/${group.id}/participants${query}`,
  );
  if (load.state !== "ready") return null;
  return new Map(load.data.data.map((p) => [p.user_id, p.display_name]));
}
