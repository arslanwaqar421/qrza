/** The signed-in person's debts and balances in a workspace. */

import { session } from "../auth/session";
import type { Money, PersonRef } from "./expenses";
import { segment } from "./http";
import { allOffsetPages } from "./paging";

export type DebtStatus = "open" | "partially_settled" | "settled" | "superseded" | "written_off";

/** One debt between two people, from one expense. Amounts are decimal text. */
export type DebtView = {
  id: string;
  group_id: string;
  expense_id: string;
  expense_title: string | null;
  debtor: PersonRef;
  creditor: PersonRef;
  original: Money;
  current: Money;
  /** What is still owed; payments waiting for confirmation don't lower it yet. */
  outstanding: Money;
  status: DebtStatus;
  created_at: string;
  settled_at: string | null;
};

/** A payment against a debt, as the debt lists it. */
export type DebtPayment = {
  id: string;
  /** Decimal text in the debt's currency. */
  amount: string;
  method: string;
  status: string;
  created_at: string;
};

/** One change to what a debt has outstanding, oldest first. */
export type LedgerEntry = {
  entry_type: "origination" | "settlement" | "supersede" | "write_off";
  /** Signed decimal text: "-50.00" pays the debt down. */
  amount: string;
  outstanding_after: string;
  settlement_id: string | null;
  actor_id: string;
  created_at: string;
};

export type DebtDetail = DebtView & { entries: LedgerEntry[]; settlements: DebtPayment[] };

export type PersonNet = {
  person: PersonRef;
  /** Signed decimal text: positive when they owe the signed-in person. */
  net: string;
};

export type MyBalances = {
  currency: string;
  owed_to_me: string;
  i_owe: string;
  /** Signed decimal text: positive when the signed-in person is owed overall. */
  net: string;
  /** Everyone with a net other than zero. */
  people: PersonNet[];
};

export type DebtFilters = {
  role?: "debtor" | "creditor";
  status?: DebtStatus;
  group_id?: string;
  counterparty_id?: string;
};

const workspacePath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}`;

/** Every debt the signed-in person is a party to (superseded ones left out unless asked for). */
export function listMyDebts(
  workspaceId: string,
  signal?: AbortSignal,
  filters: DebtFilters = {},
): Promise<DebtView[]> {
  return allOffsetPages<DebtView>(`${workspacePath(workspaceId)}/debts`, signal, filters);
}

/** The statuses of a debt that can still be paid. */
const PAYABLE_STATUSES = ["open", "partially_settled"] as const;

/**
 * The signed-in person's debts that can still be paid, newest first: one
 * request per payable status, in parallel, so settled history isn't read. A
 * debt that changed status between the two reads is listed once.
 */
export async function listMyOpenDebts(
  workspaceId: string,
  signal?: AbortSignal,
  filters: Omit<DebtFilters, "status"> = {},
): Promise<DebtView[]> {
  const lists = await Promise.all(
    PAYABLE_STATUSES.map((status) => listMyDebts(workspaceId, signal, { ...filters, status })),
  );
  const byId = new Map<string, DebtView>();
  for (const debt of lists.flat()) byId.set(debt.id, debt);
  return [...byId.values()].sort(
    (a, b) => b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id),
  );
}

/** One debt with the payments recorded against it. */
export function getDebt(
  workspaceId: string,
  debtId: string,
  signal?: AbortSignal,
): Promise<DebtDetail> {
  return session.authorized<DebtDetail>(`${workspacePath(workspaceId)}/debts/${segment(debtId)}`, {
    signal,
  });
}

/**
 * The workspace Owner closes a debt for its whole outstanding amount. Never a
 * debt the Owner owes, and not while a payment on it waits for an answer.
 */
export function writeOffDebt(workspaceId: string, debtId: string): Promise<DebtDetail> {
  return session.authorized<DebtDetail>(
    `${workspacePath(workspaceId)}/debts/${segment(debtId)}/write-off`,
    { method: "POST" },
  );
}

/** What the signed-in person owes and is owed, with each person, across groups. */
export function myBalances(workspaceId: string, signal?: AbortSignal): Promise<MyBalances> {
  return session.authorized<MyBalances>(`${workspacePath(workspaceId)}/balances/me`, { signal });
}

/** A debt that can still be paid: open or partly paid. */
export function isPayable(debt: Pick<DebtView, "status">): boolean {
  return debt.status === "open" || debt.status === "partially_settled";
}
