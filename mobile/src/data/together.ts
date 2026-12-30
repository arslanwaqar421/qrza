/**
 * One payment over several bills: how an amount spreads over them, and which
 * payments were recorded together. Pure, like settleUp.ts.
 */

import type { DebtView } from "../api/debts";
import type { Money, PersonRef } from "../api/expenses";
import type { Settlement } from "../api/settlements";
import { formatMinor } from "./expenseForm";
import { minorUnits } from "./settleUp";

const ZERO = BigInt(0);

/** The API's limit on the bills of one payment. */
export const BILLS_MAX = 50;

/** What can still be paid on one bill between two people. */
export type Bill = { debtId: string; title: string; payable: bigint };

/** What each of two people still has to pay the other, oldest bill first. */
export type Between = {
  iOwe: Bill[];
  theyOwe: Bill[];
  /** What was already paid each way and waits for an answer. */
  waiting: { iOwe: bigint; theyOwe: bigint };
  other: PersonRef | null;
};

/**
 * The bills between the signed-in person and `personId` with something left to
 * pay, less the payments that wait for an answer. Null when an amount can't be
 * read: a sum that leaves a bill out would mislead.
 */
export function billsBetween(
  debts: DebtView[],
  pending: Pick<Settlement, "debt_id" | "status" | "amount">[],
  me: string,
  personId: string,
): Between | null {
  const held = new Map<string, bigint>();
  for (const payment of pending) {
    if (payment.status !== "pending") continue;
    const units = minorUnits(payment.amount.amount, payment.amount.currency);
    if (units === null) return null;
    held.set(payment.debt_id, (held.get(payment.debt_id) ?? ZERO) + units);
  }
  const found: Between = {
    iOwe: [],
    theyOwe: [],
    waiting: { iOwe: ZERO, theyOwe: ZERO },
    other: null,
  };
  const oldest = [...debts].sort(
    (a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id),
  );
  for (const debt of oldest) {
    const mine = debt.debtor.id === me && debt.creditor.id === personId;
    const theirs = debt.creditor.id === me && debt.debtor.id === personId;
    if (!mine && !theirs) continue;
    found.other = mine ? debt.creditor : debt.debtor;
    const owed = minorUnits(debt.outstanding.amount, debt.outstanding.currency);
    if (owed === null) return null;
    const asked = held.get(debt.id) ?? ZERO;
    found.waiting[mine ? "iOwe" : "theyOwe"] += asked;
    const payable = owed - asked;
    if (payable <= ZERO) continue;
    (mine ? found.iOwe : found.theyOwe).push({
      debtId: debt.id,
      title: debt.expense_title ?? "Expense",
      payable,
    });
  }
  return { ...found, iOwe: found.iOwe.slice(0, BILLS_MAX), theyOwe: found.theyOwe.slice(0, BILLS_MAX) };
}

export function totalOf(bills: Bill[]): bigint {
  return bills.reduce((sum, bill) => sum + bill.payable, ZERO);
}

/** `amount` over the bills in order, each paid in full before the next; the ones it reaches. */
export function spread(amount: bigint, bills: Bill[]): { debtId: string; units: bigint }[] {
  const parts: { debtId: string; units: bigint }[] = [];
  let left = amount;
  for (const bill of bills) {
    if (left <= ZERO) break;
    const units = left < bill.payable ? left : bill.payable;
    parts.push({ debtId: bill.debtId, units });
    left -= units;
  }
  return parts;
}

/** Payments shown as one: made together, so asked about and answered together. */
export type Together<T> = { items: [T, ...T[]]; amount: Money };

/**
 * Payments grouped by `keyOf` and when they were recorded: the API gives those of
 * one request the same moment. In the order given; amounts of one group add up.
 */
export function together<T extends { created_at: string; amount: Money }>(
  payments: T[],
  keyOf: (payment: T) => string,
): Together<T>[] {
  const groups = new Map<string, [T, ...T[]]>();
  for (const payment of payments) {
    const { currency } = payment.amount;
    const units = minorUnits(payment.amount.amount, currency);
    // One that can't be added up stays on its own.
    const id =
      units === null
        ? `alone ${groups.size}`
        : `${keyOf(payment)} ${currency} ${payment.created_at}`;
    const group = groups.get(id);
    if (group) group.push(payment);
    else groups.set(id, [payment]);
  }
  return [...groups.values()].map((items) => {
    if (items.length === 1) return { items, amount: items[0].amount };
    const { currency } = items[0].amount;
    const units = items.reduce((sum, p) => sum + (minorUnits(p.amount.amount, currency) ?? ZERO), ZERO);
    return { items, amount: { amount: formatMinor(units, currency), currency } };
  });
}
