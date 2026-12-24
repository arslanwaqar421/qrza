/** A workspace's audit log (API spec 11.2), for its Owner and Admins. */

import { session } from "../auth/session";
import { shiftDay } from "../data/expenseForm";
import type { ActivityItem } from "./activity";
import { segment } from "./http";
import type { CursorPage } from "./paging";
import type { Workspace } from "./workspaces";

export type AuditEvent = ActivityItem & {
  group_id: string | null;
  actor_type: string;
  /** What changed, as recorded. The API has already masked what must not be read. */
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
};

/** The endpoint's own query names. `from` is inclusive and `to` exclusive. */
export type AuditFilters = {
  actor_id?: string;
  action?: string;
  entity_type?: string;
  entity_id?: string;
  group_id?: string;
  from?: string;
  to?: string;
};

export const AUDIT_PAGE_LIMIT = 50;

/** The newest page of the log, or the one after `cursor` (a page's `next_cursor`). */
export function listAuditEvents(
  workspaceId: string,
  filters: AuditFilters = {},
  cursor: string | null = null,
  signal?: AbortSignal,
): Promise<CursorPage<AuditEvent>> {
  const query: Record<string, string | number> = { limit: AUDIT_PAGE_LIMIT };
  for (const [key, value] of Object.entries(filters)) {
    if (value) query[key] = value;
  }
  if (cursor) query.cursor = cursor;
  return session.authorized<CursorPage<AuditEvent>>(
    `/workspaces/${segment(workspaceId)}/audit-events`,
    { query, signal },
  );
}

/** Reading is allowed in archived workspaces too. */
export function canReadAuditLog(workspace: Workspace): boolean {
  return workspace.role === "owner" || workspace.role === "admin";
}

/** When a YYYY-MM-DD day begins on this device, as a timestamp. */
function startOfDay(day: string): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(year, month - 1, date).toISOString();
}

/**
 * The `from` and `to` that cover whole local days, the To day included. Either
 * day may be left empty; each one given must already be a valid day.
 */
export function periodFilters(fromDay: string, toDay: string): Pick<AuditFilters, "from" | "to"> {
  const period: Pick<AuditFilters, "from" | "to"> = {};
  if (fromDay) period.from = startOfDay(fromDay);
  if (toDay) period.to = startOfDay(shiftDay(toDay, 1));
  return period;
}

/** Who did it, in plain words. */
export function auditActorName(event: Pick<AuditEvent, "actor">, myId: string | null): string {
  if (event.actor === null) return "QRZA";
  if (event.actor.id === myId) return "You";
  return event.actor.display_name ?? "A former member";
}
