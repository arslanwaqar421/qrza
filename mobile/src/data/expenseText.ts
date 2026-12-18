import type { ExpenseSummary } from "../api/expenses";
import { direction, formatAmount, magnitude } from "./money";

/** Where an expense leaves the signed-in person, from their share and net. */
export function myNetText(
  expense: Pick<ExpenseSummary, "status" | "my_share" | "my_net" | "amount">,
): string {
  if (expense.status === "reversed") return "Reversed";
  const way = direction(expense.my_net);
  if (way === "unknown") return "Balance unavailable";
  if (way === "settled") {
    return direction(expense.my_share) === "settled" ? "Not involved" : "Settled";
  }
  const amount = formatAmount(magnitude(expense.my_net), expense.amount.currency);
  return way === "owed" ? `You get back ${amount}` : `You owe ${amount}`;
}
