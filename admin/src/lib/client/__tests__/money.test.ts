import { describe, expect, it } from "vitest";

import { formatAmount, fromMinor, toMinor, trimDecimal } from "../money";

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

describe("toMinor and fromMinor", () => {
  it.each([
    ["1200.00", "120000"],
    ["1200.5", "120050"],
    ["12", "1200"],
    ["-0.07", "-7"],
    ["9999999999999999.99", "999999999999999999"],
  ])("%s", (input, minor) => {
    expect(toMinor(input)?.toString()).toBe(minor);
  });

  it.each(["1.234", "1e5", "", "1,500"])("is null for %j", (input) => {
    expect(toMinor(input)).toBeNull();
  });

  it.each([
    ["120000", "1200.00"],
    ["7", "0.07"],
    ["-150", "-1.50"],
    ["0", "0.00"],
  ])("%s back to %s", (minor, text) => {
    expect(fromMinor(BigInt(minor))).toBe(text);
  });
});
