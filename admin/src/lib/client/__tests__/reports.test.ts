import { describe, expect, it } from "vitest";

import { ApiError, describeError } from "../api";
import {
  chartMonths,
  monthLabel,
  monthsBefore,
  NO_PERIOD,
  periodError,
  reportQuery,
} from "../reports";

describe("report query", () => {
  it("sends only what was chosen", () => {
    expect(reportQuery(NO_PERIOD)).toBe("");
    expect(reportQuery({ from: "2026-01-01", to: "" })).toBe("?from=2026-01-01");
    expect(reportQuery({ from: "", to: "2026-02-01" })).toBe("?to=2026-02-01");
    expect(reportQuery({ from: "2026-01-01", to: "2026-02-01" })).toBe("?from=2026-01-01&to=2026-02-01");
    expect(reportQuery(NO_PERIOD, true)).toBe("?oversight=true");
    expect(reportQuery({ from: "2026-01-01", to: "" }, true)).toBe("?from=2026-01-01&oversight=true");
  });
});

describe("report period", () => {
  it("accepts 366 days counting both ends and refuses 367, across a leap day", () => {
    expect(periodError({ from: "2027-03-01", to: "2028-02-29" })).toBeNull();
    expect(periodError({ from: "2027-03-01", to: "2028-03-01" })).toMatch(/at most 366 days/);
    expect(periodError({ from: "2026-01-01", to: "2027-01-01" })).toBeNull();
    expect(periodError({ from: "2026-01-01", to: "2027-01-02" })).toMatch(/at most 366 days/);
  });

  it("refuses an end before the start, and allows one day or one date alone", () => {
    expect(periodError({ from: "2026-05-02", to: "2026-05-01" })).toMatch(/must not be before/);
    expect(periodError({ from: "2026-05-01", to: "2026-05-01" })).toBeNull();
    expect(periodError({ from: "2000-01-01", to: "" })).toBeNull();
    expect(periodError({ from: "", to: "2000-01-01" })).toBeNull();
  });

  it("has words for the API's refusals that also fit the audit log", () => {
    expect(describeError(new ApiError(503, "report_timeout"))).toMatch(/shorter period/);
    expect(describeError(new ApiError(422, "invalid_period"))).toMatch(/before the end date.*a report covers at most 366/);
  });
});

describe("month text", () => {
  it("is built from the text", () => {
    expect(monthLabel("2026-12")).toBe("Dec 2026");
    expect(monthLabel("2027-01")).toBe("Jan 2027");
    expect(monthLabel("2026-13")).toBe("2026-13");
    expect(monthLabel("soon")).toBe("soon");
  });
});

describe("months for a chart", () => {
  it("counts back across a year", () => {
    expect(monthsBefore("2027-01", 1)).toBe("2027-01");
    expect(monthsBefore("2027-02", 6)).toBe("2026-09");
    expect(monthsBefore("2026-12", 12)).toBe("2026-01");
  });

  it("fills the months without expenses and keeps to the period", () => {
    const rows = [
      { month: "2026-10", amount: "300.00" },
      { month: "2026-12", amount: "600.00" },
    ];
    expect(chartMonths(rows, "2025-12-25", "2026-12-24", 4)).toEqual([
      { month: "2026-09", amount: "0" },
      { month: "2026-10", amount: "300.00" },
      { month: "2026-11", amount: "0" },
      { month: "2026-12", amount: "600.00" },
    ]);
    // Never before the period starts, and further back when there is something to show.
    expect(chartMonths(rows, "2026-12-01", "2026-12-24")).toHaveLength(1);
    expect(chartMonths([{ month: "2026-02", amount: "1" }, ...rows], "2025-12-25", "2026-12-24")).toHaveLength(11);
  });
});
