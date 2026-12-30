import { isUuid } from "./ids";
import type { ActivityItem, AuditEvent } from "./types";

/** How many events one page of the audit log or a group's activity shows. */
export const AUDIT_PAGE_SIZE = 50;

/** Who did something, in plain words: the system, a person, or someone no longer visible. */
export function actorName(item: Pick<ActivityItem, "actor">): string {
  if (item.actor === null) return "QRZA";
  return item.actor.display_name ?? "A former member";
}

/** A timestamp from the API as the viewer's local date and time. */
export function localDateTime(timestamp: string): string {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString();
}

/**
 * The audit log's actions (backend audit triggers and services), for the filter.
 * The API takes any action of this form; these are the ones it writes today.
 */
export const AUDIT_ACTIONS = [
  "debt.written_off",
  "expense.created",
  "expense.edited",
  "expense.reversed",
  "group.archived",
  "group.created",
  "group.restored",
  "group.updated",
  "group_invitation.created",
  "invitation.created",
  "member.joined",
  "member.left",
  "member.rejoined",
  "member.removed",
  "member.role_changed",
  "oversight.read",
  "ownership_transfer.offered",
  "participant.added",
  "participant.handed_over",
  "participant.left",
  "participant.rejoined",
  "participant.removed",
  "payment_account.revealed",
  "security.access_denied",
  "settlement.confirmed",
  "settlement.recorded",
  "workspace.archived",
  "workspace.oversight_changed",
  "workspace.restored",
  "workspace.updated",
] as const;

/** An action in plain words: "expense.created" reads "Expense created". */
export function actionLabel(action: string): string {
  const words = action.replace(/[._]/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/**
 * The start of a local calendar day (YYYY-MM-DD) as an ISO timestamp, or null
 * for anything else. ``nextDay`` gives the start of the following day, for an
 * exclusive end.
 */
export function startOfLocalDay(day: string, nextDay = false): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!match) return null;
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + (nextDay ? 1 : 0));
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

export interface AuditFilters {
  actor_id: string;
  action: string;
  group_id: string;
  /** Local calendar days, YYYY-MM-DD; "to" is inclusive here and sent as the next day's start. */
  from: string;
  to: string;
}

export const NO_FILTERS: AuditFilters = { actor_id: "", action: "", group_id: "", from: "", to: "" };

const ACTION_PATTERN = /^[a-z_]+\.[a-z_]+$/;

/** The API query for the filters; values that aren't of the API's form are left out. */
export function auditQuery(filters: AuditFilters, cursor: string | null): string {
  const query = new URLSearchParams();
  if (isUuid(filters.actor_id)) query.set("actor_id", filters.actor_id);
  if (ACTION_PATTERN.test(filters.action)) query.set("action", filters.action);
  if (isUuid(filters.group_id)) query.set("group_id", filters.group_id);
  const from = startOfLocalDay(filters.from);
  const to = startOfLocalDay(filters.to, true);
  if (from) query.set("from", from);
  if (to) query.set("to", to);
  query.set("limit", String(AUDIT_PAGE_SIZE));
  if (cursor !== null) query.set("cursor", cursor);
  return query.toString();
}

export interface FieldChange {
  /** "display_name" reads "Display name". */
  field: string;
  before: string;
  after: string;
}

/** One recorded value in plain words. */
function valueText(value: unknown): string {
  if (value === undefined || value === null || value === "") return "None";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

/** What an event changed, field by field; fields that stayed the same are left out. */
export function fieldChanges({ before, after }: Pick<AuditEvent, "before" | "after">): FieldChange[] {
  return [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])]
    .map((key) => ({
      field: actionLabel(key),
      before: valueText(before?.[key]),
      after: valueText(after?.[key]),
    }))
    .filter((change) => change.before !== change.after);
}
