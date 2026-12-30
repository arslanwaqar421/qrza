/**
 * Which screen a notification opens, from the ids it carries and nothing else
 * (its title and body are never read here). Every id is checked to be a UUID
 * before it goes into a route, so a payload can't steer the app anywhere
 * unexpected.
 */

import type { Href } from "expo-router";

import type { UnreadCount } from "../api/notifications";
import { isUuid } from "../data/ids";

export type NotificationRef = {
  workspace_id?: unknown;
  entity_type?: unknown;
  entity_id?: unknown;
  /** How many payments it is about: here in a push, in `data` in the inbox. */
  count?: unknown;
  data?: unknown;
};

/** The notifications inbox: where anything without a usable target goes. */
export const INBOX: Href = "/notifications";

export function targetFor(ref: NotificationRef | null | undefined): Href {
  const workspaceId = ref?.workspace_id;
  if (!isUuid(workspaceId)) return INBOX;
  // A recurring expense that failed names its group and template in `data`.
  const data = typeof ref?.data === "object" && ref.data !== null ? ref.data : {};
  const {
    group_id: groupId,
    recurring_expense_id: recurringId,
    count = ref?.count,
  } = data as { group_id?: unknown; recurring_expense_id?: unknown; count?: unknown };
  if (isUuid(groupId) && isUuid(recurringId)) {
    return {
      pathname: "/workspaces/[workspaceId]/groups/[groupId]/recurring",
      params: { workspaceId, groupId },
    };
  }
  const entityId = ref?.entity_id;
  if (isUuid(entityId)) {
    if (ref?.entity_type === "group") {
      return {
        pathname: "/workspaces/[workspaceId]/groups/[groupId]",
        params: { workspaceId, groupId: entityId },
      };
    }
    // Several payments made together are answered on Settle up; one has its own screen.
    if (ref?.entity_type === "settlement" && Number(count) > 1) {
      return { pathname: "/workspaces/[workspaceId]/settle", params: { workspaceId } };
    }
    if (ref?.entity_type === "settlement") {
      return {
        pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
        params: { workspaceId, settlementId: entityId },
      };
    }
    if (ref?.entity_type === "expense") {
      return {
        pathname: "/workspaces/[workspaceId]/expenses/[expenseId]",
        params: { workspaceId, expenseId: entityId },
      };
    }
  }
  return { pathname: "/workspaces/[workspaceId]", params: { workspaceId } };
}

/** The notification id a push carries, when it is a UUID. */
export function notificationIdOf(data: unknown): string | null {
  if (typeof data !== "object" || data === null) return null;
  const id = (data as { notification_id?: unknown }).notification_id;
  return isUuid(id) ? id : null;
}

/** The unread count as shown: nothing at zero, "99+" past 99. */
export function unreadText(count: UnreadCount | undefined): string | null {
  if (!count) return null;
  if (count.more) return "99+";
  return count.count > 0 ? String(count.count) : null;
}
