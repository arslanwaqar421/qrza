import { canManageInvitations, canReadAuditLog } from "@/lib/client/permissions";
import type { Workspace } from "@/lib/client/types";

export interface Tab {
  /** Path after /workspaces/[workspaceId]; "" is the home dashboard. */
  path: string;
  label: string;
}

/** The workspace's sections. Later screens add their tab here. */
export function workspaceTabs(workspace: Workspace): Tab[] {
  return [
    { path: "", label: "Home" },
    { path: "/members", label: "Members" },
    { path: "/groups", label: "Groups" },
    { path: "/debts", label: "Debts" },
    { path: "/categories", label: "Categories" },
    { path: "/reports", label: "Reports" },
    ...(canManageInvitations(workspace) ? [{ path: "/invitations", label: "Invitations" }] : []),
    ...(canReadAuditLog(workspace) ? [{ path: "/audit", label: "Audit log" }] : []),
    { path: "/settings", label: "Settings" },
  ];
}
