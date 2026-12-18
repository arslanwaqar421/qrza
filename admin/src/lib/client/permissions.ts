import type { Workspace, WorkspaceRole } from "./types";

/**
 * What the UI offers to whom (API Specification, section 3.2). These only hide
 * buttons; the API and the database decide, and the UI shows their refusals.
 */
const ADMINS: readonly WorkspaceRole[] = ["owner", "admin"];

function active(workspace: Workspace): boolean {
  return workspace.status === "active";
}

export function canEditWorkspace(workspace: Workspace): boolean {
  return active(workspace) && ADMINS.includes(workspace.role);
}

/** Only an organization workspace can be archived; a personal one cannot. */
export function canArchiveWorkspace(workspace: Workspace): boolean {
  return active(workspace) && workspace.type === "organization" && workspace.role === "owner";
}
