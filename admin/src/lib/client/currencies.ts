/** Currencies the API accepts (backend core/money.py SUPPORTED_CURRENCIES). */
export const CURRENCIES = ["PKR", "USD", "EUR", "GBP", "AED", "SAR", "QAR", "CAD", "AUD", "INR", "JPY"] as const;

/** Decimal places of each currency (backend core/money.py _EXPONENTS, ISO 4217). */
const EXPONENTS: Record<(typeof CURRENCIES)[number], number> = {
  PKR: 2,
  USD: 2,
  EUR: 2,
  GBP: 2,
  AED: 2,
  SAR: 2,
  QAR: 2,
  CAD: 2,
  AUD: 2,
  INR: 2,
  JPY: 0,
};

/** Decimal places the API takes for ``currency``; 2, its most, for a code it doesn't list. */
export function currencyExponent(currency: string): number {
  return (EXPONENTS as Record<string, number>)[currency] ?? 2;
}

/**
 * An input ``pattern`` for an amount in ``currency``, as the API takes it: up to
 * 16 whole digits and at most the currency's decimal places (none for JPY).
 */
export function amountPattern(currency: string): string {
  const places = currencyExponent(currency);
  return places === 0 ? "[0-9]{1,16}" : `[0-9]{1,16}(\\.[0-9]{1,${places}})?`;
}
