/**
 * Paying debts: what is left to pay on one, the payment form's checks and the
 * request it makes, and nets with people. Pure, so every rule is tested
 * without a screen. Money stays in whole minor units (BigInt) or decimal text.
 */

import { ApiError, messageFor } from "../api/errors";
import type { DebtDetail, DebtView, PersonNet } from "../api/debts";
import { NOTE_MAX, type NewSettlement, type SettlementMethod } from "../api/settlements";
import { currencyDecimals, formatMinor, parseMoney } from "./expenseForm";
import { direction, formatAmount, magnitude } from "./money";
import { cleanMultiline, expenseNotesError } from "./textRules";

const ZERO = BigInt(0);
const TEN = BigInt(10);
const DECIMAL = /^(\d+)(?:\.(\d+))?$/;

/**
 * Unsigned decimal text from the API as whole minor units of the currency, or
 * null when it isn't a plain amount with at most the currency's decimals
 * (extra zero decimals are fine).
 */
export function minorUnits(text: string, currency: string): bigint | null {
  const match = DECIMAL.exec(text.trim());
  if (!match) return null;
  const decimals = currencyDecimals(currency);
  const fraction = match[2] ?? "";
  if (/[^0]/.test(fraction.slice(decimals))) return null;
  const kept = fraction.slice(0, decimals).padEnd(decimals, "0");
  return BigInt(match[1]) * TEN ** BigInt(decimals) + BigInt(kept || "0");
}

/**
 * What can still be paid on a debt: what is outstanding less the payments
 * waiting for confirmation (the API counts those too), never below zero; null
 * when an amount can't be read.
 */
export function payableUnits(debt: Pick<DebtDetail, "outstanding" | "settlements">): bigint | null {
  const currency = debt.outstanding.currency;
  const outstanding = minorUnits(debt.outstanding.amount, currency);
  if (outstanding === null) return null;
  let pending = ZERO;
  for (const payment of debt.settlements) {
    if (payment.status !== "pending") continue;
    const units = minorUnits(payment.amount, currency);
    if (units === null) return null;
    pending += units;
  }
  const left = outstanding - pending;
  return left > ZERO ? left : ZERO;
}

export type PaymentForm = {
  amount: string;
  /** "" until a method is picked. */
  method: SettlementMethod | "";
  note: string;
};

export type PaymentErrors = { amount?: string; method?: string; note?: string };

export type CheckedPayment =
  | { ok: true; body: NewSettlement }
  | { ok: false; errors: PaymentErrors; first: string };

/** A new payment: the whole of what can still be paid, no method yet. */
export function newPaymentForm(payable: bigint, currency: string): PaymentForm {
  return { amount: payable > ZERO ? formatMinor(payable, currency) : "", method: "", note: "" };
}

/**
 * Check the payment form against what can still be paid and, when it's right,
 * build the request body. Problems are in app-owned words.
 */
export function checkPayment(
  form: PaymentForm,
  debtId: string,
  currency: string,
  payable: bigint,
): CheckedPayment {
  const errors: PaymentErrors = {};
  const amount = parseMoney(form.amount, currency);
  if (amount.error !== undefined) errors.amount = amount.error;
  else if (amount.value > payable) {
    errors.amount =
      payable > ZERO
        ? `That's more than the ${formatAmount(formatMinor(payable, currency), currency)} left to pay.`
        : "Nothing is left to pay on this debt.";
  }
  if (!form.method) errors.method = "Pick how it was paid.";
  const noteProblem = expenseNotesError(form.note, NOTE_MAX);
  if (noteProblem) errors.note = noteProblem;

  const first = errors.amount ?? errors.method ?? errors.note;
  if (first !== undefined || amount.value === undefined || !form.method) {
    return { ok: false, errors, first: first ?? "Check the payment." };
  }
  return {
    ok: true,
    body: {
      debt_id: debtId,
      amount: { amount: formatMinor(amount.value, currency), currency },
      method: form.method,
      note: cleanMultiline(form.note) || null,
    },
  };
}

/** Why saying a payment arrived was refused, in words. */
export function confirmError(error: unknown): string {
  return error instanceof ApiError && error.code === "settlement_exceeds_outstanding"
    ? "The debt has gone down since this was recorded. Reject it and ask them to record it again."
    : messageFor(error);
}

/** A rejection's optional note: the same rules as a payment's. */
export function rejectNoteError(note: string): string | undefined {
  return expenseNotesError(note, NOTE_MAX);
}

/**
 * The signed-in person's net with each person over the given payable debts,
 * as the balances endpoint words it: positive when they owe the signed-in
 * person. People whose debts cancel out, and unreadable amounts, are left out.
 */
export function netsFromDebts(debts: DebtView[], me: string): PersonNet[] {
  const nets = new Map<string, { person: PersonNet["person"]; units: bigint; currency: string }>();
  for (const debt of debts) {
    const currency = debt.outstanding.currency;
    const units = minorUnits(debt.outstanding.amount, currency);
    if (units === null) continue;
    let other: PersonNet["person"];
    let signed: bigint;
    if (debt.creditor.id === me) {
      other = debt.debtor;
      signed = units;
    } else if (debt.debtor.id === me) {
      other = debt.creditor;
      signed = -units;
    } else {
      continue;
    }
    const found = nets.get(other.id);
    if (found && found.currency === currency) found.units += signed;
    else if (!found) nets.set(other.id, { person: other, units: signed, currency });
  }
  const out: PersonNet[] = [];
  for (const { person, units, currency } of nets.values()) {
    if (units === ZERO) continue;
    const text = formatMinor(units < ZERO ? -units : units, currency);
    out.push({ person, net: units < ZERO ? `-${text}` : text });
  }
  return out;
}

/** A net with someone, from the signed-in person's side. */
export function netWithText(net: string, currency: string): string {
  const way = direction(net);
  if (way === "unknown") return "Balance unavailable";
  if (way === "settled") return "Settled up";
  const amount = formatAmount(magnitude(net), currency);
  return way === "owed" ? `Owes you ${amount}` : `You owe ${amount}`;
}

/** Where the signed-in person stands in a whole group, from their own net there. */
export function myStandingText(net: string, currency: string): string {
  const way = direction(net);
  if (way === "unknown") return "Balance unavailable";
  if (way === "settled") return "Settled up";
  const amount = formatAmount(magnitude(net), currency);
  return way === "owed" ? `You get back ${amount}` : `You owe ${amount}`;
}

/** Why nothing can be paid or answered in an archived group. */
export const GROUP_ARCHIVED_PAYMENTS = "This group is archived, so payments can't be recorded.";

/**
 * Why the signed-in person can't record a payment against this debt here, or
 * null when they can: one of its two people, not a Viewer, in an active
 * workspace and group, with something left to pay. The group is null when it
 * couldn't be read. The server still decides.
 */
export function whyCantPay(
  workspace: { status: string; role: string },
  debt: Pick<DebtView, "debtor" | "creditor" | "status">,
  me: string | null,
  payable: bigint | null,
  group: { status: string } | null = null,
): string | null {
  if (me === null || (debt.debtor.id !== me && debt.creditor.id !== me)) {
    return "Only the two people on a debt can record a payment against it.";
  }
  if (workspace.status !== "active") {
    return "This workspace is archived, so payments can't be recorded.";
  }
  if (group !== null && group.status !== "active") return GROUP_ARCHIVED_PAYMENTS;
  if (workspace.role === "viewer") return "Viewers can see debts but can't record payments.";
  if (debt.status !== "open" && debt.status !== "partially_settled") {
    return "This debt is already settled or closed.";
  }
  if (payable === null) return "This debt can't be read right now. Try again later.";
  if (payable === ZERO) {
    return "Payments waiting to be confirmed already cover what is owed. They need an answer first.";
  }
  return null;
}
