import type { RequestOptions } from "../src/api/http";
import {
  createRecurring,
  endRecurring,
  listRecurring,
  pauseRecurring,
  recurringActions,
  type RecurringExpense,
  type RecurringInput,
  recurringFailureText,
  resumeRecurring,
  scheduleText,
  skipRecurring,
} from "../src/api/recurring";

const mockSession = {
  authorized: jest.fn(async (_path: string, _options?: RequestOptions): Promise<unknown> => ({})),
};
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

afterEach(() => mockSession.authorized.mockReset());

const base = "/workspaces/w1/recurring-expenses/r1";

describe("recurring requests", () => {
  it("reads every page in the API's order", async () => {
    mockSession.authorized
      .mockResolvedValueOnce({ data: [{ id: "a" }], next_cursor: "c2" })
      .mockResolvedValueOnce({ data: [{ id: "b" }], next_cursor: null });
    await expect(listRecurring("w1", "g1")).resolves.toEqual([{ id: "a" }, { id: "b" }]);
    const path = "/workspaces/w1/groups/g1/recurring-expenses";
    expect(mockSession.authorized.mock.calls).toEqual([
      [path, { query: { limit: 100 }, signal: undefined }],
      [path, { query: { limit: 100, cursor: "c2" }, signal: undefined }],
    ]);
  });

  it("creates with no idempotency key", async () => {
    const body = { rule: "once" } as RecurringInput;
    await createRecurring("w1", "g1", body);
    expect(mockSession.authorized.mock.calls).toEqual([
      ["/workspaces/w1/groups/g1/recurring-expenses", { method: "POST", body }],
    ]);
  });

  it("pauses, resumes, skips and ends", async () => {
    await pauseRecurring("w1", "r1");
    await resumeRecurring("w1", "r1");
    await skipRecurring("w1", "r1", "2027-01-01");
    await endRecurring("w1", "r1");
    expect(mockSession.authorized.mock.calls).toEqual([
      [`${base}/pause`, { method: "POST" }],
      [`${base}/resume`, { method: "POST" }],
      [`${base}/skip`, { method: "POST", body: { date: "2027-01-01" } }],
      [base, { method: "DELETE" }],
    ]);
  });
});

describe("who is offered which action", () => {
  const group = { status: "active" as const };
  const people = [{ user_id: "u1", role: "member" as const, status: "active" as const }];
  const item = (extra: Partial<RecurringExpense> = {}) =>
    ({ status: "active", rule: "monthly", created_by: "u1", ...extra }) as RecurringExpense;
  const offered = (
    extra: Partial<RecurringExpense>,
    role: "owner" | "admin" | "member" | "viewer" = "member",
    status: "active" | "archived" = "active",
  ) => recurringActions(item(extra), "u1", { role, status }, group, people);

  it("goes by status and rule", () => {
    expect(offered({})).toEqual(["pause", "skip", "delete"]);
    expect(offered({ rule: "once" })).toEqual(["pause", "delete"]);
    expect(offered({ status: "paused" })).toEqual(["resume", "delete"]);
    expect(offered({ status: "ended" })).toEqual([]);
  });

  it("goes by role, creator and whether expenses can be added", () => {
    expect(offered({ created_by: "u2" })).toEqual([]);
    expect(offered({ created_by: "u2" }, "owner")).toHaveLength(3);
    expect(offered({ created_by: "u2" }, "admin")).toHaveLength(3);
    expect(offered({}, "viewer")).toEqual([]);
    expect(offered({}, "owner", "archived")).toEqual([]);
    expect(
      recurringActions(
        item(),
        "u1",
        { role: "owner", status: "active" },
        { status: "archived" },
        people,
      ),
    ).toEqual([]);
    expect(
      recurringActions(item(), "u1", { role: "owner", status: "active" }, group, []),
    ).toEqual([]);
  });
});

it("says schedules and failures in words", () => {
  expect(scheduleText("once", 1)).toBe("Once");
  expect(scheduleText("monthly", 1)).toBe("Every month");
  expect(scheduleText("weekly", 2)).toBe("Every 2 weeks");
  expect(recurringFailureText("creator_left")).toContain("no longer in the workspace");
  for (const code of ["something_new", "constructor"]) {
    expect(recurringFailureText(code)).toBe(
      "The last attempt could not be added. Check its details.",
    );
  }
});
