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
 * An amount with at most ``exponent`` decimals (the currency's own, see
 * currencyExponent) as a count of minor units, for exact sums: "1200.5" with 2
 * is 120050, "1200" with 0 (JPY) is 1200. Null when it is not such an amount.
 */
export function toMinor(decimal: string, exponent: number): bigint | null {
  const fraction = exponent > 0 ? `(?:\\.(\\d{1,${exponent}}))?` : "";
  const match = new RegExp(`^(-?)(\\d+)${fraction}$`).exec(decimal.trim());
  if (!match) return null;
  const [, minus, whole, digits = ""] = match;
  const minor = BigInt(whole + digits.padEnd(exponent, "0"));
  return minus ? -minor : minor;
}

/** Minor units back to a decimal with ``exponent`` places, e.g. 120050 with 2 -> "1200.50". */
export function fromMinor(minor: bigint, exponent: number): string {
  const negative = minor < BigInt(0);
  const sign = negative ? "-" : "";
  const abs = (negative ? -minor : minor).toString();
  if (exponent === 0) return `${sign}${abs}`;
  const digits = abs.padStart(exponent + 1, "0");
  return `${sign}${digits.slice(0, -exponent)}.${digits.slice(-exponent)}`;
}

/** An amount for reading at a glance: "11550.00" is "11,550", "250.50" stays "250.50". */
export function tidyAmount(decimal: string): string {
  return formatAmount(decimal)?.text.replace(/\.0+$/, "") ?? "?";
}
