/**
 * Format a decimal amount from the API (e.g. "-1500.5") with thousands
 * separators, without going through floating point. Returns the absolute value
 * and its sign separately so the UI can say "owes" or "is owed", or null when
 * the amount is not a plain decimal.
 */
export function formatAmount(decimal: string): { sign: -1 | 0 | 1; text: string } | null {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(decimal.trim());
  if (!match) return null;
  const [, minus, whole, fraction = ""] = match;
  const wholeDigits = whole.replace(/^0+(?=\d)/, "");
  const grouped = wholeDigits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const text = fraction ? `${grouped}.${fraction}` : grouped;
  const zero = /^0*$/.test(wholeDigits) && /^0*$/.test(fraction);
  return { sign: zero ? 0 : minus ? -1 : 1, text };
}

/**
 * Drop trailing zeros after a decimal point, and the point itself when nothing
 * is left: the API sends percentages and shares as e.g. "60.0000" or "2.5000".
 * Text without a point is returned unchanged.
 */
export function trimDecimal(text: string): string {
  if (!text.includes(".")) return text;
  return text.replace(/0+$/, "").replace(/\.$/, "");
}

/**
 * An amount with at most two decimals (e.g. "1200.5") as a count of minor units
 * (120050), for exact sums; null when it is not such an amount.
 */
export function toMinor(decimal: string): bigint | null {
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(decimal.trim());
  if (!match) return null;
  const [, minus, whole, fraction = ""] = match;
  const minor = BigInt(whole + fraction.padEnd(2, "0"));
  return minus ? -minor : minor;
}

/** Minor units back to a decimal with two places, e.g. 120050 -> "1200.50". */
export function fromMinor(minor: bigint): string {
  const negative = minor < BigInt(0);
  const digits = (negative ? -minor : minor).toString().padStart(3, "0");
  return `${negative ? "-" : ""}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}
