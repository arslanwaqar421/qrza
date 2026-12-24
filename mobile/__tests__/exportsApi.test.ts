import { exportBody, getExport, requestExport } from "../src/api/exports";

const mockAuthorized = jest.fn(async (..._args: unknown[]) => ({}));
jest.mock("../src/auth/session", () => ({
  get session() {
    return { authorized: mockAuthorized };
  },
}));

beforeEach(() => mockAuthorized.mockClear());

describe("exports API", () => {
  it("asks for a personal export with no group and never oversight", async () => {
    await requestExport("w/1", {
      scope: "personal",
      format: "csv",
      groupId: "ignored",
      from: "2026-12-01",
      to: "2026-12-24",
    });
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%2F1/exports", {
      method: "POST",
      body: {
        scope: "personal",
        format: "csv",
        filters: { from: "2026-12-01", to: "2026-12-24" },
      },
      signal: undefined,
    });
    const body = JSON.stringify(mockAuthorized.mock.calls[0][1]);
    expect(body).not.toContain("oversight");
    expect(body).not.toContain("group_id");
  });

  it("always sends the group for a group export", async () => {
    await requestExport("w1", {
      scope: "group",
      format: "pdf",
      groupId: "g1",
      from: "2026-12-01",
      to: "2026-12-24",
    });
    expect(mockAuthorized.mock.calls[0][1]).toMatchObject({
      body: {
        scope: "group",
        format: "pdf",
        filters: { group_id: "g1", from: "2026-12-01", to: "2026-12-24" },
      },
    });
    expect(JSON.stringify(mockAuthorized.mock.calls[0][1])).not.toContain("oversight");
  });

  it("refuses a group export without a group", () => {
    expect(() =>
      exportBody({ scope: "group", format: "csv", from: "2026-12-01", to: "2026-12-24" }),
    ).toThrow();
  });

  it("reads one export by id", async () => {
    const { signal } = new AbortController();
    await getExport("w1", "e/1", signal);
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/exports/e%2F1", { signal });
  });
});
