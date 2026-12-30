"use client";

import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useRef, type ReactNode } from "react";

import { isUuid } from "./ids";
import { useLoad, type Load } from "./use-load";

/**
 * One notification (GET /me/notifications). ``title`` and ``body`` are plain
 * text from fixed templates: shown as text, never as markup.
 */
export interface AppNotification {
  id: string;
  workspace_id: string | null;
  category: string;
  title: string;
  body: string;
  entity_type: string | null;
  entity_id: string | null;
  data: Record<string, unknown>;
  read_at: string | null;
  created_at: string;
}

/** Unread notifications; ``count`` stops at 99 and ``more`` says there are more. */
export interface UnreadCount {
  count: number;
  more: boolean;
}

/** How many notifications one page of the inbox shows. */
export const NOTIFICATION_PAGE_SIZE = 50;

/** The unread count as shown: nothing at zero, "99+" past 99. */
export function unreadText(count: UnreadCount | undefined): string | null {
  if (!count) return null;
  if (count.more) return "99+";
  return count.count > 0 ? String(count.count) : null;
}

/**
 * The admin page a notification opens, from the ids it carries and nothing
 * else (its title and body are never read here), or null when it has none.
 * Every id is checked to be a UUID before it goes into a path.
 */
export function notificationHref(
  item: Pick<AppNotification, "workspace_id" | "category" | "entity_type" | "entity_id" | "data">,
): string | null {
  const workspaceId = item.workspace_id;
  if (workspaceId === null || !isUuid(workspaceId)) return null;
  const base = `/workspaces/${workspaceId}`;
  // Several payments made together are confirmed together on the workspace's home.
  if (item.category === "settlement_pending" && Number(item.data.count) > 1) return base;
  const groupId = item.data.group_id;
  if (typeof groupId !== "string" || !isUuid(groupId)) return base;
  const group = `${base}/groups/${groupId}`;
  const recurringId = item.data.recurring_expense_id;
  if (typeof recurringId === "string" && isUuid(recurringId)) return `${group}/recurring`;
  if (item.entity_type === "expense" && item.entity_id !== null && isUuid(item.entity_id)) {
    return `${group}/expenses/${item.entity_id}`;
  }
  // Payments are listed together; there is no page for one alone.
  if (item.entity_type === "settlement") return `${group}/payments`;
  return group;
}

interface UnreadState {
  load: Load<UnreadCount>;
  /** Read the count again, e.g. after marking notifications read. */
  reload: () => void;
}

const UnreadContext = createContext<UnreadState | null>(null);

/** The signed-in user's unread count. Only use inside UnreadProvider. */
export function useUnread(): UnreadState {
  const state = useContext(UnreadContext);
  if (!state) throw new Error("useUnread must be used inside UnreadProvider");
  return state;
}

/** Reads the unread count, and again on every page change. */
export function UnreadProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { load, reload } = useLoad<UnreadCount>("/me/notifications/unread-count");
  // The first read happens on mount; read again whenever the page changes,
  // keeping the shown count until the new one arrives.
  const shownFor = useRef(pathname);
  useEffect(() => {
    if (shownFor.current === pathname) return;
    shownFor.current = pathname;
    reload();
  }, [pathname, reload]);
  return <UnreadContext.Provider value={{ load, reload }}>{children}</UnreadContext.Provider>;
}
