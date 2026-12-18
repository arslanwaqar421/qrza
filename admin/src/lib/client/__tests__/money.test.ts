import { describe, expect, it } from "vitest";

import { formatAmount, money } from "../money";

describe("formatAmount", () => {
  it.each([
    ["1500.00", 1, "1,500.00"],
    ["-1234567.5", -1, "1,234,567.5"],
    ["0.00", 0, "0.00"],
    ["-0.00", 0, "0.00"],
    ["9999999999999999.99", 1, "9,999,999,999,999,999.99"],
    ["12", 1, "12"],
    ["not money", 0, "not money"],
  ] as const)("%s", (input, sign, text) => {
    expect(formatAmount(input)).toEqual({ sign, text });
  });

  it("prefixes the currency", () => {
    expect(money("PKR", "2500.00")).toBe("PKR 2,500.00");
  });
});
