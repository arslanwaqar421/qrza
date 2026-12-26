/** A group's recurring and scheduled expenses (API spec 11.4), as the signed-in user. */

import { session } from "../auth/session";
import { type ExpenseInput, whyCantAddExpense } from "./expenses";
import type { Group } from "./groups";
import { segment } from "./http";
import { allPages } from "./paging";
import type { Participant } from "./participants";
import type { GroupWorkspace } from "./workspaces";

/** "once" is a scheduled one-off expense: added on its start date, then ended. */
export type RecurringRule = "once" | "daily" | "weekly" | "monthly" | "yearly";
export type RecurringStatus = "active" | "paused" | "ended";
export type RecurringAction = "pause" | "resume" | "skip" | "delete";

/** The create-expense body without its date; each occurrence is dated that day. */
export type RecurringTemplate = Omit<ExpenseInput, "expense_date">;

export type Schedule = {
  rule: RecurringRule;
  /** Every how many days, weeks, months or years; 1 for "once". */
  interval: number;
  /** YYYY-MM-DD. */
  start_date: string;
  /** YYYY-MM-DD; null for no end, and always for "once". */
  end_date: string | null;
};

export type RecurringInput = Schedule & { template: RecurringTemplate };

export type RecurringExpense = RecurringInput & {
  id: string;
  group_id: string;
  created_by: string;
  /** Null once ended. */
  next_occurrence: string | null;
  status: RecurringStatus;
  skipped_dates: string[];
  last_error_code: string | null;
};

/** The API's limits on a schedule. */
export const INTERVAL_MAX = 12;
export const START_AHEAD_DAYS = 366;
export const LATEST_END = "2100-12-31";

const workspacePath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}`;
const groupPath = (workspaceId: string, groupId: string) =>
  `${workspacePath(workspaceId)}/groups/${segment(groupId)}/recurring-expenses`;
const itemPath = (workspaceId: string, id: string) =>
  `${workspacePath(workspaceId)}/recurring-expenses/${segment(id)}`;

/** Every one of the group's, oldest first. */
export function listRecurring(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
): Promise<RecurringExpense[]> {
  return allPages<RecurringExpense>(groupPath(workspaceId, groupId), signal);
}

/** This endpoint takes no Idempotency-Key, so a lost reply must not be retried blindly. */
export function createRecurring(
  workspaceId: string,
  groupId: string,
  body: RecurringInput,
): Promise<RecurringExpense> {
  return session.authorized<RecurringExpense>(groupPath(workspaceId, groupId), {
    method: "POST",
    body,
  });
}

export function pauseRecurring(workspaceId: string, id: string): Promise<RecurringExpense> {
  return session.authorized<RecurringExpense>(`${itemPath(workspaceId, id)}/pause`, {
    method: "POST",
  });
}

export function resumeRecurring(workspaceId: string, id: string): Promise<RecurringExpense> {
  return session.authorized<RecurringExpense>(`${itemPath(workspaceId, id)}/resume`, {
    method: "POST",
  });
}

export function skipRecurring(
  workspaceId: string,
  id: string,
  date: string,
): Promise<RecurringExpense> {
  return session.authorized<RecurringExpense>(`${itemPath(workspaceId, id)}/skip`, {
    method: "POST",
    body: { date },
  });
}

/** End it for good; the expenses it already added stay. */
export function endRecurring(workspaceId: string, id: string): Promise<void> {
  return session.authorized<void>(itemPath(workspaceId, id), { method: "DELETE" });
}

// What to offer and say; the server still decides.

/**
 * The actions to offer on one item: to its creator and to workspace Owners and
 * Admins, until it has ended, and only while they could add an expense to the
 * group.
 */
export function recurringActions(
  item: Pick<RecurringExpense, "status" | "rule" | "created_by">,
  me: string | null,
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Pick<Group, "status">,
  participants: Pick<Participant, "user_id" | "role" | "status">[],
): RecurringAction[] {
  if (item.status === "ended") return [];
  if (whyCantAddExpense(workspace, group, participants, me) !== null) return [];
  const mine = me !== null && item.created_by === me;
  if (!mine && workspace.role !== "owner" && workspace.role !== "admin") return [];
  if (item.status === "paused") return ["resume", "delete"];
  return item.rule === "once" ? ["pause", "delete"] : ["pause", "skip", "delete"];
}

export const REPEAT_UNITS: Record<Exclude<RecurringRule, "once">, string> = {
  daily: "day",
  weekly: "week",
  monthly: "month",
  yearly: "year",
};

export const RECURRING_STATUS_LABELS: Record<RecurringStatus, string> = {
  active: "Active",
  paused: "Paused",
  ended: "Ended",
};

/** A schedule in words: "Once", "Every month", "Every 2 weeks". */
export function scheduleText(rule: RecurringRule, interval: number): string {
  if (rule === "once") return "Once";
  const unit = REPEAT_UNITS[rule];
  return interval === 1 ? `Every ${unit}` : `Every ${interval} ${unit}s`;
}

// A Map, so a code such as "constructor" can never match an inherited property.
const FAILURES = new Map<string, string>(
  Object.entries({
    creator_left: "the person who created it is no longer in the workspace",
    creator_inactive: "the person who created it no longer has an active account",
    creator_no_access: "the person who created it can no longer add expenses to this group",
    group_archived: "the group was archived",
    workspace_archived: "the workspace was archived",
    invalid_expense: "its details are no longer valid, for example someone on it left the group",
    invalid_template: "its details are no longer valid",
    retries_exhausted: "the service kept failing",
  }),
);

/** Why the last occurrence wasn't added, in plain words; the code itself is never shown. */
export function recurringFailureText(code: string): string {
  const reason = FAILURES.get(code);
  return reason
    ? `The last attempt could not be added: ${reason}.`
    : "The last attempt could not be added. Check its details.";
}
