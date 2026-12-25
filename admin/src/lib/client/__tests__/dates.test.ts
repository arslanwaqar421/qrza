import { describe, expect, it } from "vitest";

import { timeAgo } from "../dates";

describe("timeAgo", () => {
  const now = new Date(2026, 11, 25, 15, 0);

  it.each([
    [new Date(2026, 11, 25, 14, 59, 40), "just now"],
    [new Date(2026, 11, 25, 14, 55), "5 minutes ago"],
    [new Date(2026, 11, 25, 13, 0), "2 hours ago"],
    [new Date(2026, 11, 24, 23, 0), "yesterday"],
    [new Date(2026, 11, 21, 9, 0), "4 days ago"],
    [new Date(2026, 11, 1, 9, 0), "2026-12-01"],
    // A clock a little ahead of this one.
    [new Date(2026, 11, 25, 15, 1), "just now"],
  ])("%s reads %s", (date, text) => {
    expect(timeAgo(date.toISOString(), now)).toBe(text);
  });

  it("returns what isn't a time as it is", () => {
    expect(timeAgo("soon", now)).toBe("soon");
  });
});
