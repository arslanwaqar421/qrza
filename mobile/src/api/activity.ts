/** A group's activity timeline (API spec 11.2), newest first. */

import { session } from "../auth/session";
import { segment } from "./http";
import type { CursorPage } from "./paging";

export type ActivityItem = {
  id: string;
  /** Null for something QRZA did itself; a null name for someone no longer visible. */
  actor: { id: string; display_name: string | null } | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  summary: string;
  created_at: string;
};

export const ACTIVITY_PAGE_LIMIT = 50;

/** The newest page of a group's activity, or the one after `cursor` (a page's `next_cursor`). */
export function listGroupActivity(
  workspaceId: string,
  groupId: string,
  cursor: string | null = null,
  signal?: AbortSignal,
): Promise<CursorPage<ActivityItem>> {
  return session.authorized<CursorPage<ActivityItem>>(
    `/workspaces/${segment(workspaceId)}/groups/${segment(groupId)}/activity`,
    {
      query: cursor ? { limit: ACTIVITY_PAGE_LIMIT, cursor } : { limit: ACTIVITY_PAGE_LIMIT },
      signal,
    },
  );
}

/** Who did it, in plain words. */
export function actorName(item: Pick<ActivityItem, "actor">, myId: string | null): string {
  if (item.actor === null) return "QRZA";
  if (item.actor.id === myId) return "You";
  return item.actor.display_name ?? "A former participant";
}
