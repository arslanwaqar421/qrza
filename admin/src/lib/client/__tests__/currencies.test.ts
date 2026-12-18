import { describe, expect, it } from "vitest";

import { amountPattern, CURRENCIES, currencyExponent } from "../currencies";

/** How a browser applies an input's pattern: the whole value must match. */
function accepts(pattern: string, value: string): boolean {
  return new RegExp(`^(?:${pattern})$`, "v").test(value);
}

describe("currencyExponent", () => {
  it("has no decimals for JPY and two for every other listed currency", () => {
    expect(currencyExponent("JPY")).toBe(0);
    for (const code of CURRENCIES.filter((c) => c !== "JPY")) expect(currencyExponent(code)).toBe(2);
  });

  it("falls back to two decimals for a code it doesn't know", () => {
    expect(currencyExponent("XYZ")).toBe(2);
  });
});

describe("amountPattern", () => {
  it.each([
    ["PKR", "1500", true],
    ["PKR", "1500.5", true],
    ["PKR", "1500.50", true],
    ["PKR", "1500.505", false],
    ["JPY", "1200", true],
    ["JPY", "1200.00", false],
    ["JPY", "1200.5", false],
    ["USD", "12345678901234567", false],
    ["USD", "-5", false],
  ] as const)("%s %j: %s", (currency, value, ok) => {
    expect(accepts(amountPattern(currency), value)).toBe(ok);
  });
});
