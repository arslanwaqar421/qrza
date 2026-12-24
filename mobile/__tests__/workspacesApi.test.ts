import {
  archiveWorkspace,
  canRestoreWorkspace,
  listWorkspaces,
  restoreWorkspace,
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
  currency_locked: false,
};

describe("workspaces API", () => {
  it("reads every page of the list, the largest page at a time", async () => {
    mockAuthorized.mockResolvedValueOnce({ data: [workspace], next_cursor: null });
    const found = await listWorkspaces();
    expect(found.map((w) => w.id)).toEqual(["w1"]);
    expect(mockAuthorized).toHaveBeenCalledTimes(1);
    expect(mockAuthorized.mock.calls[0][0]).toBe("/workspaces");
    expect(mockAuthorized.mock.calls[0][1].query).toEqual({ limit: 100 });
  });

  it("encodes ids in paths", async () => {
    mockAuthorized.mockResolvedValue(workspace);
    await archiveWorkspace("../groups");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/..%2Fgroups/archive", {
      method: "POST",
    });
  });

  it("restores with POST on the encoded path", async () => {
    mockAuthorized.mockResolvedValue(workspace);
    await restoreWorkspace("../groups");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/..%2Fgroups/restore", {
      method: "POST",
    });
  });

  it.each([
    ["archived organization, owner", { status: "archived" as const }, true],
    ["active workspace", {}, false],
    ["archived, admin", { status: "archived" as const, role: "admin" as const }, false],
    ["archived, viewer", { status: "archived" as const, role: "viewer" as const }, false],
    ["archived personal", { status: "archived" as const, type: "personal" as const }, false],
  ])("canRestoreWorkspace: %s", (_name, change, expected) => {
    expect(canRestoreWorkspace({ ...workspace, role: "owner", ...change })).toBe(expected);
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
    expect(changesFrom(workspace, same)).toEqual({ details: {}, settings: {} });
  });

  it("trims, and clears the description with null", () => {
    expect(
      changesFrom(
        { ...workspace, description: "old" },
        { ...same, name: " Flat 5C ", description: "  " },
      ),
    ).toEqual({ details: { name: "Flat 5C", description: null }, settings: {} });
  });

  it("never sends a locked currency", () => {
    expect(changesFrom({ ...workspace, currency_locked: true }, { ...same, currency: "USD" })).toEqual({
      details: {},
      settings: {},
    });
  });

  it("picks up currency and payment changes", () => {
    expect(changesFrom(workspace, { ...same, currency: "USD", policy: "recipient_confirmation" })).toEqual(
      { details: {}, settings: { base_currency: "USD", settlement_policy: "recipient_confirmation" } },
    );
  });
});
