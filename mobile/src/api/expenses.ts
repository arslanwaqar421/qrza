/** A group's expenses, one expense, its history and reversing it, as the signed-in user. */

import { session } from "../auth/session";
import { segment } from "./http";
import type { Page } from "./paging";
import type { Role } from "./workspaces";

/** Decimal text and its currency, e.g. { amount: "6000.00", currency: "PKR" }. */
export type Money = { amount: string; currency: string };
export type PersonRef = { id: string; display_name: string | null };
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
/** The API's largest page (`PAGE_MAX`). */
export const EXPENSE_PAGE_MAX = 200;

const workspacePath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}`;
const expensePath = (workspaceId: string, expenseId: string) =>
  `${workspacePath(workspaceId)}/expenses/${segment(expenseId)}`;

/**
 * One page of a group's expenses, newest expense date first. `limit` is
 * kept between 1 and the API's largest page.
 */
export function listGroupExpenses(
  workspaceId: string,
  groupId: string,
  signal?: AbortSignal,
  offset = 0,
  limit = EXPENSE_PAGE_LIMIT,
): Promise<Page<ExpenseSummary>> {
  const size = Number.isFinite(limit)
    ? Math.min(EXPENSE_PAGE_MAX, Math.max(1, Math.floor(limit)))
    : EXPENSE_PAGE_LIMIT;
  return session.authorized<Page<ExpenseSummary>>(
    `${workspacePath(workspaceId)}/groups/${segment(groupId)}/expenses`,
    {
      query: offset ? { limit: size, offset } : { limit: size },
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
  const revision: unknown = expense.revision_no;
  if (typeof revision !== "number" || !Number.isSafeInteger(revision) || revision < 1) {
    throw new Error("invalid_revision");
  }
  return session.authorized<Expense>(`${expensePath(workspaceId, expense.id)}/reverse`, {
    method: "POST",
    body: { reason },
    ifMatch: `"${expense.revision_no}"`,
  });
}

// What to offer; the server still decides.

/**
 * Its creator, or a workspace Owner or Admin, while the workspace and group are
 * active, nothing has been settled against it and it isn't reversed already.
 * Never a Viewer.
 */
export function canReverse(
  expense: Pick<Expense, "status" | "created_by" | "has_completed_settlements">,
  me: string | null,
  workspaceRole: Role,
  workspaceActive: boolean,
  groupActive: boolean,
): boolean {
  if (!workspaceActive || !groupActive) return false;
  if (expense.status !== "active" || expense.has_completed_settlements) return false;
  if (workspaceRole === "viewer") return false;
  return (
    workspaceRole === "owner" ||
    workspaceRole === "admin" ||
    (me !== null && expense.created_by.id === me)
  );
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
