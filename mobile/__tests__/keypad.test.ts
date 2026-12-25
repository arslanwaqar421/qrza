import { monthGrid, monthTitle, shiftMonth } from "../src/data/calendar";
import { grouped, pressKey, typed } from "../src/data/keypad";

const type = (keys: string, currency = "PKR", start = "") =>
  [...keys].reduce((amount, key) => pressKey(amount, key === "<" ? "erase" : key, currency), start);

describe("the amount keypad", () => {
  it.each([
    ["1200", "1200"],
    ["12.5", "12.5"],
    ["12.505", "12.50"],
    ["1..2", "1.2"],
    [".5", "0.5"],
    ["007", "7"],
    ["0.07", "0.07"],
    ["12<", "1"],
    ["1<<", ""],
    ["12.<", "12"],
  ])("makes %s into %s", (keys, amount) => expect(type(keys)).toBe(amount));

  it("takes no decimals where the currency has none", () => {
    expect(type("15.00", "JPY")).toBe("1500");
  });

  it("stops at the most digits an amount can have", () => {
    expect(type("12345678901234567")).toBe("1234567890123456");
  });

  it("shows thousands, and only for a plain amount", () => {
    expect(grouped("1234567.5")).toBe("1,234,567.5");
    expect(grouped("12.")).toBe("12.");
    expect(grouped("1,5")).toBe("1,5");
    expect(grouped("")).toBe("");
  });

  it("reads typing on another keyboard without its own thousands marks", () => {
    expect(typed("1,2005", "1200")).toBe("12005");
    // The mark was theirs: "1,5" may be a decimal comma.
    expect(typed("1,5", "1,")).toBe("1,5");
    expect(typed("1500.50", "")).toBe("1500.50");
  });
});

describe("the calendar", () => {
  it("lays a month out in weeks from Monday", () => {
    const weeks = monthGrid("2026-12");
    expect(weeks[0]).toEqual([
      null,
      "2026-12-01",
      "2026-12-02",
      "2026-12-03",
      "2026-12-04",
      "2026-12-05",
      "2026-12-06",
    ]);
    expect(weeks.at(-1)).toEqual([
      "2026-12-28",
      "2026-12-29",
      "2026-12-30",
      "2026-12-31",
      null,
      null,
      null,
    ]);
    expect(monthGrid("2028-02").flat().filter(Boolean)).toHaveLength(29);
  });

  it("moves between months over a year's end", () => {
    expect(shiftMonth("2026-12", 1)).toBe("2027-01");
    expect(shiftMonth("2026-01", -1)).toBe("2025-12");
    expect(monthTitle("2026-12")).toBe("December 2026");
  });
});
