/** A group's activity timeline (API spec 11.2), newest first. */

import { session } from "../auth/session";
import { segment } from "./http";
import type { Page } from "./paging";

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

export function listGroupActivity(
  workspaceId: string,
  groupId: string,
  offset = 0,
  signal?: AbortSignal,
): Promise<Page<ActivityItem>> {
  return session.authorized<Page<ActivityItem>>(
    `/workspaces/${segment(workspaceId)}/groups/${segment(groupId)}/activity`,
    {
      query: offset ? { limit: ACTIVITY_PAGE_LIMIT, offset } : { limit: ACTIVITY_PAGE_LIMIT },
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
