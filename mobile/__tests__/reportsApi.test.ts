import { getGroupReport, getPersonalReport } from "../src/api/reports";

const mockAuthorized = jest.fn(async (..._args: unknown[]) => ({}));
jest.mock("../src/auth/session", () => ({
  get session() {
    return { authorized: mockAuthorized };
  },
}));

beforeEach(() => mockAuthorized.mockClear());

describe("reports API", () => {
  it("asks for the personal report with no dates unless set", async () => {
    await getPersonalReport("w/1", {});
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%2F1/reports/personal", {
      query: {},
      signal: undefined,
    });
  });

  it("asks for a group's report with its dates and never oversight", async () => {
    const { signal } = new AbortController();
    await getGroupReport("w1", "g/1", { from: "2026-12-01", to: "2026-12-24" }, signal);
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/reports/groups/g%2F1", {
      query: { from: "2026-12-01", to: "2026-12-24" },
      signal,
    });
  });

  it("sends only the side that is set", async () => {
    await getPersonalReport("w1", { to: "2026-12-24" });
    expect(mockAuthorized.mock.calls[0][1]).toEqual({ query: { to: "2026-12-24" } });
  });
});
