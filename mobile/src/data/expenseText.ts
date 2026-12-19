import type { ExpenseSummary } from "../api/expenses";
import { direction, formatAmount, magnitude } from "./money";

/**
 * What the signed-in person put into an expense, from their share and net.
 * The net is what they paid minus their share, fixed when the expense was
 * recorded: settlements don't change it, so it says what they lent or
 * borrowed, never what they still owe.
 */
export function myNetText(
  expense: Pick<ExpenseSummary, "status" | "my_share" | "my_net" | "amount">,
): string {
  if (expense.status === "reversed") return "Reversed";
  const way = direction(expense.my_net);
  const share = direction(expense.my_share);
  // A share is never negative, so a signed one is as unreadable as text.
  if (way === "unknown" || share === "unknown" || share === "owes") return "Balance unavailable";
  if (way === "settled") return share === "settled" ? "Not involved" : "You paid your share";
  const amount = formatAmount(magnitude(expense.my_net), expense.amount.currency);
  return way === "owed" ? `You lent ${amount}` : `You borrowed ${amount}`;
}
