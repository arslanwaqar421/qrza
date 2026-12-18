"use client";

import { createContext, useContext } from "react";

import type { Workspace } from "./types";

export interface WorkspaceState {
  workspace: Workspace;
  /** Fetch the workspace again, e.g. after an edit. */
  reload: () => void;
}

export const WorkspaceContext = createContext<WorkspaceState | null>(null);

/** The workspace of the current /workspaces/[workspaceId] page. */
export function useWorkspace(): WorkspaceState {
  const state = useContext(WorkspaceContext);
  if (!state) throw new Error("useWorkspace must be used inside a workspace page");
  return state;
}
