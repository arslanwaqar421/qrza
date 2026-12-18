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
