import type { IconName } from "@/components/icon";
import { canManageInvitations, canReadAuditLog } from "@/lib/client/permissions";
import type { Workspace } from "@/lib/client/types";

export interface Tab {
  /** Path after /workspaces/[workspaceId]; "" is the home dashboard. */
  path: string;
  label: string;
  icon: IconName;
  /** Starts the second part of the menu: looking after the workspace. */
  gap?: boolean;
}

/** The workspace's sections, the money first. Later screens add their section here. */
export function workspaceTabs(workspace: Workspace): Tab[] {
  return [
    { path: "", label: "Home", icon: "home" },
    { path: "/groups", label: "Groups", icon: "groups" },
    { path: "/debts", label: "Debts", icon: "debts" },
    { path: "/reports", label: "Reports", icon: "reports" },
    { path: "/members", label: "Members", icon: "person", gap: true },
    ...(canManageInvitations(workspace)
      ? [{ path: "/invitations", label: "Invitations", icon: "mail" } as const]
      : []),
    { path: "/categories", label: "Categories", icon: "tag" },
    ...(canReadAuditLog(workspace) ? [{ path: "/audit", label: "Audit log", icon: "clock" } as const] : []),
    { path: "/settings", label: "Settings", icon: "settings" },
  ];
}
