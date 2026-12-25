/**
 * Money arrives from the API as decimal text ("-1200.50"); it is shown as
 * text too, so no amount ever passes through a floating-point number.
 */

const SIGNED = /^(-)?(\d+)(?:\.(\d+))?$/;
const UNSIGNED = /^(\d+)(?:\.(\d+))?$/;

/**
 * An unsigned amount (a magnitude: pass `magnitude(net)` for a signed net)
 * as "PKR 1,200.50". Anything else, a signed amount included, is shown as
 * it came, after the currency.
 */
export function formatAmount(amount: string, currency: string): string {
  const match = UNSIGNED.exec(amount.trim());
  if (!match) return `${currency} ${amount}`;
  const whole = match[1].replace(/^0+(?=\d)/, "").replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const fraction = match[2];
  // JPY has no minor unit; the API sends it without decimals.
  const decimals = currency === "JPY" ? "" : `.${(fraction ?? "").padEnd(2, "0").slice(0, 2)}`;
  return `${currency} ${whole}${decimals}`;
}

/** As `formatAmount`, without decimals that say nothing: "PKR 1,200", "PKR 0.50". */
export function formatShort(amount: string, currency: string): string {
  return formatAmount(amount, currency).replace(/\.00$/, "");
}

/** The currency and the figure apart, for an amount shown large. */
export function splitShort(amount: string, currency: string): { code: string; figure: string } {
  const text = formatShort(amount, currency);
  return { code: currency, figure: text.slice(currency.length + 1) };
}

export type Direction = "owed" | "owes" | "settled" | "unknown";

/**
 * Which way a signed net amount points, without parsing it as a number;
 * "unknown" for text that isn't a plain decimal.
 */
export function direction(net: string): Direction {
  const match = SIGNED.exec(net.trim());
  if (!match) return "unknown";
  if (/^0*$/.test(match[2] + (match[3] ?? ""))) return "settled";
  return match[1] ? "owes" : "owed";
}

/** The amount without its sign. */
export function magnitude(net: string): string {
  return net.trim().replace(/^-/, "");
}
