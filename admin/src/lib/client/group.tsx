"use client";

import { createContext, useContext } from "react";

import type { Group } from "./types";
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

/** True when the current user may change the group (never through oversight). */
export function useCanManageGroup(): boolean {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  return !oversight && group.is_manager && group.status === "active" && workspace.status === "active";
}
