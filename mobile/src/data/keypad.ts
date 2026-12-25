/** The amount as it is keyed in: plain text such as "1200.5", never a number. Pure. */

import { currencyDecimals } from "./expenseForm";

export type Key = "0" | "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "." | "erase";

/** Whole digits an amount may have, as the API keeps it. */
const WHOLE_DIGITS = 16;

/** The amount after one key; a key that can't follow changes nothing. */
export function pressKey(amount: string, key: string, currency: string): string {
  if (key === "erase") return amount.slice(0, -1);
  const decimals = currencyDecimals(currency);
  const [whole, fraction] = amount.split(".");
  if (key === ".") {
    if (decimals === 0 || fraction !== undefined) return amount;
    return `${amount || "0"}.`;
  }
  if (fraction !== undefined) return fraction.length < decimals ? amount + key : amount;
  if (whole === "0") return key;
  return whole.length < WHOLE_DIGITS ? amount + key : amount;
}

/** The amount with its thousands marked, "1,200.5"; anything but plain digits as it is. */
export function grouped(amount: string): string {
  const match = /^(\d+)(\.\d*)?$/.exec(amount);
  if (!match) return amount;
  return match[1].replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (match[2] ?? "");
}

/**
 * What was typed on another keyboard (or pasted) over the amount shown. The
 * thousands marks the field put there are taken out; a comma the person typed is
 * kept, since it may be their decimal mark.
 */
export function typed(text: string, before: string): string {
  return grouped(before) !== before && grouped(before).includes(",") ? text.replace(/,/g, "") : text;
}
