import { describe, expect, it } from "vitest";

import { formatAmount, fromMinor, tidyAmount, toMinor, trimDecimal } from "../money";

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
    ["1200.00", 2, "120000"],
    ["1200.5", 2, "120050"],
    ["12", 2, "1200"],
    ["-0.07", 2, "-7"],
    ["9999999999999999.99", 2, "999999999999999999"],
    ["1200", 0, "1200"],
    ["-35", 0, "-35"],
  ] as const)("%s with %i places", (input, exponent, minor) => {
    expect(toMinor(input, exponent)?.toString()).toBe(minor);
  });

  it.each([
    ["1.234", 2],
    ["1e5", 2],
    ["", 2],
    ["1,500", 2],
    ["1200.00", 0],
    ["1200.5", 0],
  ] as const)("is null for %j with %i places", (input, exponent) => {
    expect(toMinor(input, exponent)).toBeNull();
  });

  it.each([
    ["120000", 2, "1200.00"],
    ["7", 2, "0.07"],
    ["-150", 2, "-1.50"],
    ["0", 2, "0.00"],
    ["1200", 0, "1200"],
    ["-7", 0, "-7"],
    ["0", 0, "0"],
  ] as const)("%s back to %s places", (minor, exponent, text) => {
    expect(fromMinor(BigInt(minor), exponent)).toBe(text);
  });
});

describe("tidyAmount", () => {
  it.each([
    ["11550.00", "11,550"],
    ["250.50", "250.50"],
    ["100", "100"],
    ["0.00", "0"],
    ["9999999999999999.99", "9,999,999,999,999,999.99"],
    ["1.5e3", "?"],
  ])("%s reads %s", (decimal, text) => {
    expect(tidyAmount(decimal)).toBe(text);
  });
});
