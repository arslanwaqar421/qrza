import { checkCustomPeriod, formatMonth, presetPeriod } from "../src/data/reportPeriod";

describe("report periods", () => {
  it("sends no dates for the last 12 months", () => {
    expect(presetPeriod("year", "2026-12-24")).toEqual({});
  });

  it("runs this month from the 1st to today", () => {
    expect(presetPeriod("this_month", "2026-12-24")).toEqual({
      from: "2026-12-01",
      to: "2026-12-24",
    });
  });

  it("takes the whole last month, across a year and in a leap year", () => {
    expect(presetPeriod("last_month", "2027-01-15")).toEqual({
      from: "2026-12-01",
      to: "2026-12-31",
    });
    expect(presetPeriod("last_month", "2028-03-31")).toEqual({
      from: "2028-02-01",
      to: "2028-02-29",
    });
  });

  it("accepts 366 days counting both ends and refuses 367", () => {
    expect(checkCustomPeriod(" 2025-01-01 ", "2026-01-01", "2026-12-24")).toEqual({
      ok: true,
      period: { from: "2025-01-01", to: "2026-01-01" },
    });
    expect(checkCustomPeriod("2025-01-01", "2026-01-02", "2026-12-24")).toEqual({
      ok: false,
      toError: "Choose at most 366 days.",
    });
  });

  it("refuses an end before the start and bad dates", () => {
    expect(checkCustomPeriod("2026-02-02", "2026-02-01", "2026-12-24")).toEqual({
      ok: false,
      toError: "The end date can't be before the start date.",
    });
    expect(checkCustomPeriod("2026-02-30", "soon", "2026-12-24")).toEqual({
      ok: false,
      fromError: "That date doesn't exist.",
      toError: "Enter the date as YYYY-MM-DD, like 2026-12-18.",
    });
  });

  it("writes months from their text", () => {
    expect(formatMonth("2026-12")).toBe("Dec 2026");
    expect(formatMonth("2026-01")).toBe("Jan 2026");
    expect(formatMonth("2026-13")).toBe("2026-13");
  });
});
