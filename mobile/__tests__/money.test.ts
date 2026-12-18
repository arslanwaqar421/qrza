import { direction, formatAmount, magnitude } from "../src/data/money";

describe("money text", () => {
  it("formats amounts without floating point", () => {
    expect(formatAmount("1200.5", "PKR")).toBe("PKR 1,200.50");
    expect(formatAmount("0.07", "USD")).toBe("USD 0.07");
    expect(formatAmount("9999999999999999.99", "PKR")).toBe("PKR 9,999,999,999,999,999.99");
    expect(formatAmount("1500", "JPY")).toBe("JPY 1,500");
    expect(formatAmount("12", "AED")).toBe("AED 12.00");
  });

  it("shows anything unexpected as it came", () => {
    expect(formatAmount("abc", "PKR")).toBe("PKR abc");
    expect(formatAmount("1e3", "PKR")).toBe("PKR 1e3");
  });

  it("takes a magnitude, so a signed amount counts as malformed", () => {
    expect(formatAmount("-150.00", "PKR")).toBe("PKR -150.00");
    expect(formatAmount("+150.00", "PKR")).toBe("PKR +150.00");
    expect(formatAmount(magnitude("-150.00"), "PKR")).toBe("PKR 150.00");
  });

  it("reads the direction of a signed net", () => {
    expect(direction("150.00")).toBe("owed");
    expect(direction("-150.00")).toBe("owes");
    expect(direction("0.00")).toBe("settled");
    expect(direction("-0.00")).toBe("settled");
    expect(direction("0")).toBe("settled");
    expect(magnitude("-150.00")).toBe("150.00");
  });

  it("doesn't call text it can't read settled", () => {
    for (const text of ["abc", "+5", "1e3", "", "-", "1.", ".5", "1,000.00", "--1"]) {
      expect(direction(text)).toBe("unknown");
    }
  });
});
