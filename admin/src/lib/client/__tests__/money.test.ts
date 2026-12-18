import { describe, expect, it } from "vitest";

import { formatAmount } from "../money";

describe("formatAmount", () => {
  it.each([
    ["1500.00", 1, "1,500.00"],
    ["-1234567.5", -1, "1,234,567.5"],
    ["0.00", 0, "0.00"],
    ["-0.00", 0, "0.00"],
    ["9999999999999999.99", 1, "9,999,999,999,999,999.99"],
    ["12", 1, "12"],
  ] as const)("%s", (input, sign, text) => {
    expect(formatAmount(input)).toEqual({ sign, text });
  });

  it.each(["not money", "", "1e5", "1,500", "--1"])("is null for %j", (input) => {
    expect(formatAmount(input)).toBeNull();
  });
});
