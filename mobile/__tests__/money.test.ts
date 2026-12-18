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
  });

  it("reads the direction of a signed net", () => {
    expect(direction("150.00")).toBe("owed");
    expect(direction("-150.00")).toBe("owes");
    expect(direction("0.00")).toBe("settled");
    expect(direction("-0.00")).toBe("settled");
    expect(direction("0")).toBe("settled");
    expect(magnitude("-150.00")).toBe("150.00");
  });
});
