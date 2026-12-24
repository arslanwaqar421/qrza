import { canReadAuditLog, listAuditEvents, periodFilters } from "../src/api/audit";
import { messageFor, ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { Role, Workspace } from "../src/api/workspaces";

const mockAuthorized = jest.fn(async (_path: string, _options: RequestOptions) => ({
  data: [],
  next_cursor: null,
}));
jest.mock("../src/auth/session", () => ({
  session: {
    authorized: (path: string, options: RequestOptions) => mockAuthorized(path, options),
  },
}));

const sentQuery = () => mockAuthorized.mock.calls[0][1].query;

beforeEach(() => mockAuthorized.mockClear());

describe("listAuditEvents", () => {
  it("asks for a page of 50 and sends no unset filter", async () => {
    await listAuditEvents("w1", { actor_id: undefined, group_id: "" });
    expect(mockAuthorized.mock.calls[0][0]).toBe("/workspaces/w1/audit-events");
    expect(sentQuery()).toEqual({ limit: 50 });
  });

  it.each([
    "actor_id",
    "action",
    "entity_type",
    "entity_id",
    "group_id",
    "from",
    "to",
  ])("sends the %s filter", async (name) => {
    await listAuditEvents("w1", { [name]: "x" });
    expect(sentQuery()).toEqual({ limit: 50, [name]: "x" });
  });

  it("sends the cursor and the signal", async () => {
    const { signal } = new AbortController();
    await listAuditEvents("w1", { entity_type: "debt" }, "next", signal);
    expect(mockAuthorized.mock.calls[0][1]).toEqual({
      query: { limit: 50, entity_type: "debt", cursor: "next" },
      signal,
    });
  });
});

describe("canReadAuditLog", () => {
  it.each<[Role, boolean]>([
    ["owner", true],
    ["admin", true],
    ["member", false],
    ["viewer", false],
  ])("for a %s is %s, archived or not", (role, expected) => {
    for (const status of ["active", "archived"] as const) {
      expect(canReadAuditLog({ role, status } as Workspace)).toBe(expected);
    }
  });
});

describe("periodFilters", () => {
  // The expected values are built from local parts, so they hold in any time zone.
  const start = (year: number, month: number, day: number) =>
    new Date(year, month - 1, day).toISOString();

  it("runs from the start of From to the start of the day after To", () => {
    expect(periodFilters("2026-12-01", "2026-12-31")).toEqual({
      from: start(2026, 12, 1),
      to: start(2027, 1, 1),
    });
  });

  it("covers the whole of a single day", () => {
    expect(periodFilters("2028-02-28", "2028-02-28")).toEqual({
      from: start(2028, 2, 28),
      to: start(2028, 2, 29),
    });
  });

  it("leaves out an empty day", () => {
    expect(periodFilters("", "")).toEqual({});
    expect(periodFilters("2026-12-01", "")).toEqual({ from: start(2026, 12, 1) });
    expect(periodFilters("", "2026-12-01")).toEqual({ to: start(2026, 12, 2) });
  });
});

it("words invalid_period plainly", () => {
  expect(messageFor(new ApiError(422, "invalid_period", "detail"))).toBe(
    "Those dates don't work. The To date must be on or after the From date, and a report covers at most 366 days.",
  );
});
