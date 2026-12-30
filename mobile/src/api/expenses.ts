/** A group's expenses, one expense, its history and reversing it, as the signed-in user. */

import { session } from "../auth/session";
import type { Attachment } from "./files";
import { segment } from "./http";
import type { Group } from "./groups";
import type { CursorPage } from "./paging";
import type { Participant } from "./participants";
import type { GroupWorkspace } from "./workspaces";

/** Decimal text and its currency, e.g. { amount: "6000.00", currency: "PKR" }. */
export type Money = { amount: string; currency: string };
export type PersonRef = {
  id: string;
  display_name: string | null;
  /** Only where the API sends it: debts and balances. */
  avatar_id?: string | null;
};
export type SplitMethod = "equal" | "exact" | "percentage" | "shares";

export type ExpenseSummary = {
  id: string;
  group_id: string;
  status: "active" | "reversed";
  title: string;
  amount: Money;
  category: { id: string; name: string | null };
  /** YYYY-MM-DD. */
  expense_date: string;
  split_method: SplitMethod;
  revision_no: number;
  version: number;
  created_by: PersonRef;
  /** Who paid, or paid the most of it; null only when that can't be told. */
  paid_by?: PersonRef | null;
  payer_count?: number;
  /** The signed-in person's share, unsigned decimal text. */
  my_share: string;
  /** What they paid minus their share: signed decimal text, negative when they owe. */
  my_net: string;
  created_at: string;
  updated_at: string;
};

export type Payer = { user_id: string; amount: string };

export type SplitLine = {
  user_id: string;
  share: string;
  /** The input the split method used, when it uses one. */
  amount?: string | null;
  percent?: string | null;
  shares?: string | null;
};

export type Debt = {
  id: string;
  debtor_id: string;
  creditor_id: string;
  original: string;
  outstanding: string;
  status: string;
};

export type Expense = ExpenseSummary & {
  description: string | null;
  payers: Payer[];
  splits: SplitLine[];
  debts: Debt[];
  /** Money has moved against it, so it can no longer be edited or reversed. */
  has_completed_settlements: boolean;
  /** Receipts. */
  attachments: Attachment[];
};

export type RevisionKind = "original" | "edit" | "correction" | "reversal";

export type Revision = {
  revision_no: number;
  kind: RevisionKind;
  title: string;
  description: string | null;
  amount: Money;
  expense_date: string;
  split_method: SplitMethod;
  reason: string | null;
  created_by: PersonRef;
  created_at: string;
};

/** The API's limit on a reversal's reason, in characters. */
export const REASON_MAX = 500;
/** One page of a group's expenses; "Load more" asks for the next. */
export const EXPENSE_PAGE_LIMIT = 50;
/** The API's largest page (`CURSOR_PAGE_MAX`). */
export const EXPENSE_PAGE_MAX = 100;

const workspacePath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}`;
const expensePath = (workspaceId: string, expenseId: string) =>
  `${workspacePath(workspaceId)}/expenses/${segment(expenseId)}`;

/** The API's limit on the search text, in characters. */
export const SEARCH_MAX = 120;

/** What narrows a group's expense list; an unset or empty one isn't sent. */
export type ExpenseFilters = {
  /** Text in the title or notes. */
  q?: string;
  /** A user id. */
  paid_by?: string;
  category_id?: string;
  /** Expense dates, YYYY-MM-DD, both included. */
  from?: string;
  to?: string;
};

/**
 * One page of a group's expenses, newest expense date first: the first page,
 * or the one after `cursor` (a page's `next_cursor`). `limit` is kept between
 * 1 and the API's largest page.
 */
export function listGroupExpenses(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
  cursor: string | null = null,
  limit = EXPENSE_PAGE_LIMIT,
  filters: ExpenseFilters = {},
): Promise<CursorPage<ExpenseSummary>> {
  const size = Number.isFinite(limit)
    ? Math.min(EXPENSE_PAGE_MAX, Math.max(1, Math.floor(limit)))
    : EXPENSE_PAGE_LIMIT;
  const set = Object.fromEntries(Object.entries(filters).filter(([, value]) => value));
  return session.authorized<CursorPage<ExpenseSummary>>(
    `${workspacePath(workspaceId)}/groups/${segment(groupId)}/expenses`,
    {
      query: { ...set, ...(cursor ? { limit: size, cursor } : { limit: size }) },
      signal,
    },
  );
}

export function getExpense(
  workspaceId: string,
  expenseId: string,
  signal?: AbortSignal,
): Promise<Expense> {
  return session.authorized<Expense>(expensePath(workspaceId, expenseId), { signal });
}

export async function getExpenseHistory(
  workspaceId: string,
  expenseId: string,
  signal?: AbortSignal,
): Promise<Revision[]> {
  const found = await session.authorized<{ items: Revision[] }>(
    `${expensePath(workspaceId, expenseId)}/history`,
    { signal },
  );
  return found.items;
}

/** Who paid and how much, as decimal text in the expense currency. */
export type PayerInput = { user_id: string; amount: string };

/** One person sharing; only the input of the split method is set. */
export type SplitParticipantInput =
  | { user_id: string }
  | { user_id: string; amount: string }
  | { user_id: string; percent: string }
  | { user_id: string; shares: string };

/** The money part of an expense: what a preview takes besides the group. */
export type LedgerInput = {
  amount: Money;
  payers: PayerInput[];
  split: { method: SplitMethod; participants: SplitParticipantInput[] };
};

export type ExpenseInput = LedgerInput & {
  title: string;
  description: string | null;
  category_id: string;
  /** YYYY-MM-DD. */
  expense_date: string;
};

export type SplitPreview = {
  currency: string;
  shares: { user_id: string; share: string }[];
  debts: { debtor_id: string; creditor_id: string; amount: string }[];
};

/** The API's limits on an expense's text, in characters. */
export const TITLE_MAX = 120;
export const DESCRIPTION_MAX = 1000;
/** The API's limits on who is on one expense. */
export const MAX_PAYERS = 10;
export const MAX_SPLIT_PEOPLE = 50;

/** A revision fit for If-Match: a positive whole number, or nothing is sent. */
function ifMatchFor(expense: Pick<Expense, "revision_no">): string {
  const revision: unknown = expense.revision_no;
  if (typeof revision !== "number" || !Number.isSafeInteger(revision) || revision < 1) {
    throw new Error("invalid_revision");
  }
  return `"${revision}"`;
}

/**
 * Add an expense to a group. The key makes a retry of the same create (after
 * a lost reply, say) apply once: the API answers a replay with the expense it
 * already made.
 */
export function createExpense(
  workspaceId: string,
  groupId: string,
  body: ExpenseInput,
  idempotencyKey: string,
): Promise<Expense> {
  return session.authorized<Expense>(
    `${workspacePath(workspaceId)}/groups/${segment(groupId)}/expenses`,
    { method: "POST", body, idempotencyKey },
  );
}

/**
 * Replace the expense as it was read with a new revision: If-Match names that
 * revision, so the server refuses (412) if it has changed since. The reason is
 * sent only when there is one.
 */
export async function editExpense(
  workspaceId: string,
  expense: Pick<Expense, "id" | "revision_no">,
  body: ExpenseInput,
  reason?: string | null,
): Promise<Expense> {
  const ifMatch = ifMatchFor(expense);
  return session.authorized<Expense>(expensePath(workspaceId, expense.id), {
    method: "PUT",
    body: reason ? { ...body, reason } : body,
    ifMatch,
  });
}

/** Each person's share and the debts an expense would make, saving nothing. */
export function previewSplit(
  workspaceId: string,
  groupId: string,
  ledger: LedgerInput,
  signal?: AbortSignal,
): Promise<SplitPreview> {
  return session.authorized<SplitPreview>(`${workspacePath(workspaceId)}/expenses/preview-split`, {
    method: "POST",
    body: { group_id: groupId, ...ledger },
    signal,
  });
}

/**
 * Reverse the expense as it was read: If-Match names that revision, so the
 * server refuses (412) if it has changed since. A revision that isn't a
 * positive whole number is refused before anything is sent, so a malformed
 * answer can never turn into an If-Match that matches nothing, or anything.
 */
export async function reverseExpense(
  workspaceId: string,
  expense: Pick<Expense, "id" | "revision_no">,
  reason: string,
): Promise<Expense> {
  const ifMatch = ifMatchFor(expense);
  return session.authorized<Expense>(`${expensePath(workspaceId, expense.id)}/reverse`, {
    method: "POST",
    body: { reason },
    ifMatch,
  });
}

// What to offer; the server still decides.

/**
 * Who may edit or reverse an expense: its creator, or a workspace Owner or
 * Admin, while the workspace and group are active, nothing has been settled
 * against it and it isn't reversed already. Never a Viewer or a guest.
 */
export function canChange(
  expense: Pick<Expense, "status" | "created_by" | "has_completed_settlements">,
  me: string | null,
  workspaceRole: GroupWorkspace["role"],
  workspaceActive: boolean,
  groupActive: boolean,
): boolean {
  if (!workspaceActive || !groupActive) return false;
  if (expense.status !== "active" || expense.has_completed_settlements) return false;
  if (workspaceRole === "viewer" || workspaceRole === "external") return false;
  return (
    workspaceRole === "owner" ||
    workspaceRole === "admin" ||
    (me !== null && expense.created_by.id === me)
  );
}

/** Said to a guest who would otherwise look for Edit on an expense they added. */
export const GUESTS_CANT_CHANGE =
  "Guests can't edit or reverse expenses. Ask someone who manages the group to do it.";

/** The API's limit on one expense's receipts. */
export const MAX_RECEIPTS = 10;

/** An active, non-Viewer participant, with the workspace, group and expense active. */
function mayWriteReceipts(
  expense: Pick<Expense, "status">,
  me: string | null,
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Pick<Group, "status">,
  participants: Pick<Participant, "user_id" | "role" | "status">[],
): boolean {
  if (workspace.status !== "active" || group.status !== "active") return false;
  if (expense.status !== "active" || workspace.role === "viewer") return false;
  return participants.some(
    (participant) =>
      participant.user_id === me &&
      participant.status === "active" &&
      participant.role !== "viewer",
  );
}

/**
 * Who may add a receipt: the expense's creator, a payer or someone in the
 * split, if they may write in the group, while there is room for one more.
 */
export function canAttachReceipt(
  expense: Pick<Expense, "status" | "created_by" | "payers" | "splits" | "attachments">,
  me: string | null,
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Pick<Group, "status">,
  participants: Pick<Participant, "user_id" | "role" | "status">[],
): boolean {
  if (!mayWriteReceipts(expense, me, workspace, group, participants)) return false;
  if (expense.attachments.length >= MAX_RECEIPTS) return false;
  return (
    expense.created_by.id === me ||
    expense.payers.some((payer) => payer.user_id === me) ||
    expense.splits.some((line) => line.user_id === me)
  );
}

/** Who may remove a receipt: who added it, or a workspace Owner or Admin. */
export function canRemoveReceipt(
  attachment: Pick<Attachment, "attached_by">,
  expense: Pick<Expense, "status">,
  me: string | null,
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Pick<Group, "status">,
  participants: Pick<Participant, "user_id" | "role" | "status">[],
): boolean {
  if (!mayWriteReceipts(expense, me, workspace, group, participants)) return false;
  return attachment.attached_by === me || workspace.role === "owner" || workspace.role === "admin";
}

/**
 * Why the signed-in person can't edit the expense here, or null when they can:
 * it is active, nothing was settled against it, they may change it
 * (`canChange`), they are an active participant of the group, and it is in the
 * workspace's currency. The expense screen offers Edit only when this is null,
 * and the edit screen shows the reason, so the two always agree.
 */
export function whyCantEditExpense(
  expense: Pick<Expense, "status" | "created_by" | "has_completed_settlements" | "amount">,
  me: string | null,
  workspace: Pick<GroupWorkspace, "status" | "role" | "base_currency">,
  group: Pick<Group, "status">,
  participants: Pick<Participant, "user_id" | "status">[],
): string | null {
  if (expense.status !== "active") return "This expense has been reversed, so it can't be changed.";
  if (expense.has_completed_settlements) {
    return "Money has already been settled against this expense, so it can't be changed.";
  }
  if (workspace.role === "external") return GUESTS_CANT_CHANGE;
  const inGroup = participants.some(
    (participant) => participant.user_id === me && participant.status === "active",
  );
  const mayChange = canChange(
    expense,
    me,
    workspace.role,
    workspace.status === "active",
    group.status === "active",
  );
  if (!mayChange || !inGroup) {
    return "Only the person who added this expense, or a workspace Owner or Admin in the group, can edit it while the group is active.";
  }
  if (expense.amount.currency !== workspace.base_currency) {
    return `This expense is in ${expense.amount.currency}, but the workspace now uses ${workspace.base_currency}, so it can't be edited.`;
  }
  return null;
}

/**
 * Why the signed-in person can't add an expense to the group, or null when
 * they can: an active participant who isn't a Viewer, in an active group of
 * an active workspace.
 */
export function whyCantAddExpense(
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Pick<Group, "status">,
  participants: Pick<Participant, "user_id" | "role" | "status">[],
  me: string | null,
): string | null {
  if (workspace.status !== "active") {
    return "This workspace is archived, so expenses can't be added.";
  }
  if (group.status !== "active") return "This group is archived, so expenses can't be added.";
  const mine = participants.find(
    (participant) => participant.user_id === me && participant.status === "active",
  );
  if (workspace.role === "viewer" || mine?.role === "viewer") {
    return "Viewers can see expenses but can't add them.";
  }
  if (!mine) return "Only people in this group can add expenses to it.";
  return null;
}

export const SPLIT_METHOD_LABELS: Record<SplitMethod, string> = {
  equal: "Split equally",
  exact: "Split by exact amounts",
  percentage: "Split by percentage",
  shares: "Split by shares",
};

export const REVISION_KIND_LABELS: Record<RevisionKind, string> = {
  original: "Added",
  edit: "Edited",
  correction: "Corrected",
  reversal: "Reversed",
};

/** A debt still waiting to be paid, in full or in part. */
export function isOpenDebt(debt: Debt): boolean {
  return debt.status === "open" || debt.status === "partially_settled";
}
