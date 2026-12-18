import { describe, expect, it } from "vitest";

import { formatAmount, trimDecimal } from "../money";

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

describe("trimDecimal", () => {
  it.each([
    ["60.0000", "60"],
    ["12.5000", "12.5"],
    ["2.0000", "2"],
    ["1.0000", "1"],
    ["0.2500", "0.25"],
    ["0.0000", "0"],
    ["100", "100"],
    ["10", "10"],
    ["33.3333", "33.3333"],
  ])("%s -> %s", (input, output) => {
    expect(trimDecimal(input)).toBe(output);
  });
});
