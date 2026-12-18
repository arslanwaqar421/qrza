import {
  allPages,
  archiveWorkspace,
  listWorkspaces,
  updateWorkspace,
  type Workspace,
} from "../src/api/workspaces";
import { changesFrom } from "../src/data/workspaceForm";

const mockAuthorized = jest.fn();
jest.mock("../src/auth/session", () => ({
  session: { authorized: (...args: unknown[]) => mockAuthorized(...args) },
}));

const workspace: Workspace = {
  id: "w1",
  type: "organization",
  name: "Flat 4B",
  description: null,
  base_currency: "PKR",
  settlement_policy: "automatic",
  status: "active",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  role: "owner",
};

describe("workspaces API", () => {
  it("reads every page of the list", async () => {
    mockAuthorized
      .mockResolvedValueOnce({ items: [workspace], next_offset: 100 })
      .mockResolvedValueOnce({ items: [{ ...workspace, id: "w2" }], next_offset: null });
    const found = await listWorkspaces();
    expect(found.map((w) => w.id)).toEqual(["w1", "w2"]);
    expect(mockAuthorized.mock.calls[1][1].query).toEqual({ limit: 100, offset: 100 });
  });

  it("stops after a fixed number of pages", async () => {
    const load = jest.fn(async (offset: number) => ({ items: [offset], next_offset: offset + 1 }));
    expect(await allPages(load)).toHaveLength(10);
  });

  it("encodes ids in paths", async () => {
    mockAuthorized.mockResolvedValue(workspace);
    await archiveWorkspace("../groups");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/..%2Fgroups/archive", {
      method: "POST",
    });
  });

  it("sends only the changes with PATCH", async () => {
    mockAuthorized.mockResolvedValue(workspace);
    await updateWorkspace("w1", { name: "Flat 5C" });
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1", {
      method: "PATCH",
      body: { name: "Flat 5C" },
    });
  });
});

describe("changesFrom", () => {
  const same = { name: "Flat 4B", description: "", currency: "PKR", policy: "automatic" as const };

  it("finds nothing to change when nothing changed", () => {
    expect(changesFrom(workspace, same)).toEqual({});
  });

  it("trims, and clears the description with null", () => {
    expect(
      changesFrom(
        { ...workspace, description: "old" },
        { ...same, name: " Flat 5C ", description: "  " },
      ),
    ).toEqual({ name: "Flat 5C", description: null });
  });

  it("picks up currency and payment changes", () => {
    expect(changesFrom(workspace, { ...same, currency: "USD", policy: "recipient_confirmation" })).toEqual(
      { base_currency: "USD", settlement_policy: "recipient_confirmation" },
    );
  });
});
