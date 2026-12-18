/**
 * Money arrives from the API as decimal text ("-1200.50"); it is shown as
 * text too, so no amount ever passes through a floating-point number.
 */

const DECIMAL = /^(-)?(\d+)(?:\.(\d+))?$/;

/** "1200.5" in PKR → "PKR 1,200.50"; the sign is left to the caller. */
export function formatAmount(amount: string, currency: string): string {
  const match = DECIMAL.exec(amount.trim());
  if (!match) return `${currency} ${amount}`;
  const whole = match[2].replace(/^0+(?=\d)/, "").replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const fraction = match[3];
  // JPY has no minor unit; the API sends it without decimals.
  const decimals = currency === "JPY" ? "" : `.${(fraction ?? "").padEnd(2, "0").slice(0, 2)}`;
  return `${currency} ${whole}${decimals}`;
}

export type Direction = "owed" | "owes" | "settled";

/** Which way a signed net amount points, without parsing it as a number. */
export function direction(net: string): Direction {
  const match = DECIMAL.exec(net.trim());
  if (!match || /^0*$/.test(match[2] + (match[3] ?? ""))) return "settled";
  return match[1] ? "owes" : "owed";
}

/** The amount without its sign. */
export function magnitude(net: string): string {
  return net.trim().replace(/^-/, "");
}
