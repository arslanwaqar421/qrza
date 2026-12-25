import type { ExpenseSummary } from "../api/expenses";
import type { Tone } from "../ui/MoneyRow";
import { direction, formatAmount, formatShort, magnitude } from "./money";

type Mine = Pick<ExpenseSummary, "status" | "my_share" | "my_net" | "amount">;

/**
 * What the signed-in person put into an expense, from their share and net.
 * The net is what they paid minus their share, fixed when the expense was
 * recorded: settlements don't change it, so it says what they lent or
 * borrowed, never what they still owe.
 */
export function myNetText(expense: Mine): string {
  if (expense.status === "reversed") return "Reversed";
  const way = direction(expense.my_net);
  const share = direction(expense.my_share);
  // A share is never negative, so a signed one is as unreadable as text.
  if (way === "unknown" || share === "unknown" || share === "owes") return "Balance unavailable";
  if (way === "settled") return share === "settled" ? "Not involved" : "You paid your share";
  const amount = formatAmount(magnitude(expense.my_net), expense.amount.currency);
  return way === "owed" ? `You lent ${amount}` : `You borrowed ${amount}`;
}

/** The same at the end of a line in a list: a word, and the amount it is about. */
export function myPart(expense: Mine): { word: string; amount?: string; tone: Tone } {
  if (expense.status === "reversed") return { word: "reversed", tone: "none" };
  const way = direction(expense.my_net);
  const share = direction(expense.my_share);
  if (way === "unknown" || share === "unknown" || share === "owes") {
    return { word: "unavailable", tone: "none" };
  }
  const show = (amount: string) => formatShort(amount, expense.amount.currency);
  const net = show(magnitude(expense.my_net));
  if (way === "owed") return { word: "you lent", amount: net, tone: "owed" };
  if (way === "settled" && share === "settled") return { word: "not involved", tone: "none" };
  const mine = show(expense.my_share);
  if (way === "settled") return { word: "your share", amount: mine, tone: "none" };
  // Someone who paid part of it owes less than their share.
  return net === mine
    ? { word: "your share", amount: mine, tone: "owe" }
    : { word: "you borrowed", amount: net, tone: "owe" };
}

/** "You paid PKR 3,200", "Ayesha and 1 other paid PKR 3,200". */
export function whoPaid(
  expense: Pick<ExpenseSummary, "amount" | "paid_by" | "payer_count">,
  me: string | null,
): string {
  const amount = formatShort(expense.amount.amount, expense.amount.currency);
  if (!expense.paid_by) return amount;
  const who = expense.paid_by.id === me ? "You" : (expense.paid_by.display_name ?? "Someone");
  const others = (expense.payer_count ?? 1) - 1;
  if (others < 1) return `${who} paid ${amount}`;
  return `${who} and ${others} ${others === 1 ? "other" : "others"} paid ${amount}`;
}

/** A list that is already newest first, under its days. */
export function groupByDay<T extends Pick<ExpenseSummary, "expense_date">>(
  items: readonly T[],
): { day: string; items: T[] }[] {
  const days: { day: string; items: T[] }[] = [];
  for (const item of items) {
    const last = days[days.length - 1];
    if (last?.day === item.expense_date) last.items.push(item);
    else days.push({ day: item.expense_date, items: [item] });
  }
  return days;
}
