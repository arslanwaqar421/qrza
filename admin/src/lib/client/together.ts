/**
 * One payment over several bills: how an amount spreads over them, and which
 * payments were recorded together (the mobile app has the same rules).
 */

import { currencyExponent } from "./currencies";
import { fromMinor, toMinor } from "./money";
import type { Debt, Money, Person, Settlement } from "./types";

const ZERO = BigInt(0);

/** The API's limit on the bills of one payment. */
export const BILLS_MAX = 50;

/** What can still be paid on one bill between two people, in minor units. */
export interface Bill {
  debtId: string;
  title: string;
  payable: bigint;
}

/**
 * The bills between the signed-in user and a person with something left to pay,
 * oldest first, less the payments that wait for an answer, whose sum each way is
 * ``waiting``. Null when an amount
 * can't be read: a sum that leaves a bill out would mislead.
 */
export function billsBetween(
  debts: Debt[],
  pending: Pick<Settlement, "debt_id" | "amount">[],
  me: string,
  personId: string,
): { iOwe: Bill[]; theyOwe: Bill[]; waiting: { iOwe: bigint; theyOwe: bigint } } | null {
  const held = new Map<string, bigint>();
  for (const payment of pending) {
    const units = toMinor(payment.amount.amount, currencyExponent(payment.amount.currency));
    if (units === null) return null;
    held.set(payment.debt_id, (held.get(payment.debt_id) ?? ZERO) + units);
  }
  const iOwe: Bill[] = [];
  const theyOwe: Bill[] = [];
  const waiting = { iOwe: ZERO, theyOwe: ZERO };
  const oldest = [...debts].sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id));
  for (const debt of oldest) {
    const mine = debt.debtor.id === me && debt.creditor.id === personId;
    const theirs = debt.creditor.id === me && debt.debtor.id === personId;
    if (!mine && !theirs) continue;
    const owed = toMinor(debt.outstanding.amount, currencyExponent(debt.outstanding.currency));
    if (owed === null) return null;
    const asked = held.get(debt.id) ?? ZERO;
    waiting[mine ? "iOwe" : "theyOwe"] += asked;
    const payable = owed - asked;
    if (payable <= ZERO) continue;
    (mine ? iOwe : theyOwe).push({ debtId: debt.id, title: debt.expense_title ?? "An expense", payable });
  }
  return { iOwe: iOwe.slice(0, BILLS_MAX), theyOwe: theyOwe.slice(0, BILLS_MAX), waiting };
}

export function totalOf(bills: Bill[]): bigint {
  return bills.reduce((sum, bill) => sum + bill.payable, ZERO);
}

/** ``amount`` over the bills in order, each paid in full before the next; the ones it reaches. */
export function spread(amount: bigint, bills: Bill[]): (Bill & { units: bigint })[] {
  const parts: (Bill & { units: bigint })[] = [];
  let left = amount;
  for (const bill of bills) {
    if (left <= ZERO) break;
    const units = left < bill.payable ? left : bill.payable;
    parts.push({ ...bill, units });
    left -= units;
  }
  return parts;
}

/** Payments one person made together: asked about and answered as one. */
export interface Together {
  payer: Person;
  items: [Settlement, ...Settlement[]];
  amount: Money;
}

/**
 * Payments to the user grouped by who paid and when it was recorded: the API gives
 * those of one request the same moment. In the order given; their amounts add up.
 */
export function together(payments: Settlement[]): Together[] {
  const groups = new Map<string, [Settlement, ...Settlement[]]>();
  for (const payment of payments) {
    const { amount, currency } = payment.amount;
    // One that can't be added up stays on its own.
    const readable = toMinor(amount, currencyExponent(currency)) !== null;
    const key = readable ? `${payment.payer.id} ${currency} ${payment.created_at}` : payment.id;
    const group = groups.get(key);
    if (group) group.push(payment);
    else groups.set(key, [payment]);
  }
  return [...groups.values()].map((items) => {
    const [first] = items;
    if (items.length === 1) return { payer: first.payer, items, amount: first.amount };
    const { currency } = first.amount;
    const exponent = currencyExponent(currency);
    const units = items.reduce((sum, p) => sum + (toMinor(p.amount.amount, exponent) ?? ZERO), ZERO);
    return { payer: first.payer, items, amount: { amount: fromMinor(units, exponent), currency } };
  });
}
