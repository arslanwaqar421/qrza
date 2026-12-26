/** What Home says about totals and groups, in words. Pure. */

import { type HomeGroup, isArchived, type Total } from "../api/home";
import type { Tone } from "../ui/MoneyRow";
import { direction, formatShort, magnitude } from "./money";

/** Whether anything is owed either way in this currency. */
export function isOpen(total: Total): boolean {
  return direction(total.owed_to_me) !== "settled" || direction(total.i_owe) !== "settled";
}

/** The currency shown large: the main one, or the first with anything open. */
export function leadTotal(totals: Total[]): { lead: Total | undefined; others: Total[] } {
  const open = totals.filter(isOpen);
  return { lead: open[0] ?? totals[0], others: open.slice(1) };
}

/** The line over the large amount. */
export function overallText(net: string): string {
  const way = direction(net);
  if (way === "owed") return "Overall, you get back";
  if (way === "owes") return "Overall, you owe";
  return way === "settled" ? "All settled up" : "Balance unavailable";
}

/** "You get back USD 20" for a currency that isn't the large one. */
export function otherTotalText(total: Total): string {
  const way = direction(total.net);
  if (way === "unknown") return `${total.currency}: balance unavailable`;
  if (way === "settled") return `You're even in ${total.currency}`;
  const amount = formatShort(magnitude(total.net), total.currency);
  return way === "owed" ? `You get back ${amount}` : `You owe ${amount}`;
}

/** A signed net as a list shows it at the end of a line. */
export function netParts(
  net: string,
  currency: string,
): { word: string; amount?: string; tone: Tone } {
  const way = direction(net);
  if (way === "unknown") return { word: "unavailable", tone: "none" };
  if (way === "settled") return { word: "settled up", tone: "none" };
  const amount = formatShort(magnitude(net), currency);
  return way === "owed"
    ? { word: "you get back", amount, tone: "owed" }
    : { word: "you owe", amount, tone: "owe" };
}

/** Where a group is: its workspace, or who shared it with a guest. */
export function groupPlace(group: HomeGroup): string {
  const place = group.shared_by ? `Shared by ${group.shared_by}` : group.workspace_name;
  return isArchived(group) ? `${place} · Archived` : place;
}
