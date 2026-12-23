import { TooManyItemsError } from "../src/api/errors";
import {
  acceptInvitation,
  canInvite,
  canLeave,
  canManageMember,
  createInvitation,
  createInvitationLink,
  isInvitationPreview,
  rejectInvitation,
  grantableRoles,
  inviteCodeFrom,
  listMembers,
  removeMember,
  revokeInvitation,
} from "../src/api/members";
import type { Workspace } from "../src/api/workspaces";

const mockAuthorized = jest.fn();
jest.mock("../src/auth/session", () => ({
  session: { authorized: (...args: unknown[]) => mockAuthorized(...args) },
}));

const CODE = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123-_x";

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

afterEach(() => mockAuthorized.mockReset());

describe("members API", () => {
  it("lists only active members", async () => {
    mockAuthorized.mockResolvedValue({
      data: [
        { id: "u1", display_name: "Ayesha", role: "owner", status: "active" },
        { id: "u2", display_name: "Bilal", role: "member", status: "left" },
      ],
      next_cursor: null,
    });
    const found = await listMembers("w1");
    expect(found.map((m) => m.id)).toEqual(["u1"]);
    expect(mockAuthorized.mock.calls[0][0]).toBe("/workspaces/w1/members");
    expect(mockAuthorized.mock.calls[0][1].query).toEqual({ limit: 100 });
  });

  it("follows next_cursor pages, and refuses more than twenty", async () => {
    const active = (id: string) => ({ id, display_name: id, role: "member", status: "active" });
    mockAuthorized
      .mockResolvedValueOnce({ data: [active("u1")], next_cursor: "c1" })
      .mockResolvedValueOnce({ data: [active("u2")], next_cursor: null });
    const found = await listMembers("w1");
    expect(found.map((m) => m.id)).toEqual(["u1", "u2"]);
    expect(mockAuthorized.mock.calls[1][1].query).toEqual({ limit: 100, cursor: "c1" });

    mockAuthorized.mockReset();
    mockAuthorized.mockResolvedValue({ data: [active("u")], next_cursor: "again" });
    await expect(listMembers("w1")).rejects.toBeInstanceOf(TooManyItemsError);
    expect(mockAuthorized).toHaveBeenCalledTimes(20);
  });

  it("encodes ids in paths", async () => {
    mockAuthorized.mockResolvedValue(undefined);
    await removeMember("w/1", "../u");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%2F1/members/..%2Fu", {
      method: "DELETE",
    });
    await revokeInvitation("w1", "i?x");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/invitations/i%3Fx/revoke", {
      method: "POST",
    });
  });

  it("creates invitations and accepts codes", async () => {
    mockAuthorized.mockResolvedValue({});
    await createInvitation("w1", { kind: "email", email: "a@b.pk", role: "member", expires_in_days: 7 });
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/invitations", {
      method: "POST",
      body: { kind: "email", email: "a@b.pk", role: "member", expires_in_days: 7 },
    });
    await createInvitationLink("w1", { role: "viewer", expires_in_days: 30, max_uses: 10 });
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/invitation-links", {
      method: "POST",
      body: { role: "viewer", expires_in_days: 30, max_uses: 10 },
    });
    await rejectInvitation(CODE);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/invitations/reject", {
      method: "POST",
      body: { token: CODE },
    });
    await acceptInvitation(CODE);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/invitations/accept", {
      method: "POST",
      body: { token: CODE },
    });
  });
});

describe("role rules", () => {
  it("matches the backend's matrix", () => {
    expect(grantableRoles("owner")).toEqual(["admin", "member", "viewer"]);
    expect(grantableRoles("admin")).toEqual(["member", "viewer"]);
    expect(grantableRoles("member")).toEqual([]);
    expect(canManageMember("owner", "admin")).toBe(true);
    expect(canManageMember("owner", "owner")).toBe(false);
    expect(canManageMember("admin", "admin")).toBe(false);
    expect(canManageMember("admin", "viewer")).toBe(true);
    expect(canManageMember("member", "viewer")).toBe(false);
  });

  it("offers invitations only in active organization workspaces", () => {
    expect(canInvite(workspace)).toBe(true);
    expect(canInvite({ ...workspace, type: "personal" })).toBe(false);
    expect(canInvite({ ...workspace, status: "archived" })).toBe(false);
    expect(canInvite({ ...workspace, role: "member" })).toBe(false);
  });

  it("lets everyone but the Owner leave an organization workspace", () => {
    expect(canLeave(workspace)).toBe(false);
    expect(canLeave({ ...workspace, role: "viewer" })).toBe(true);
    expect(canLeave({ ...workspace, role: "viewer", type: "personal" })).toBe(false);
    expect(canLeave({ ...workspace, role: "viewer", status: "archived" })).toBe(false);
  });
});

describe("inviteCodeFrom", () => {
  it("takes the code alone or out of the shared message", () => {
    expect(inviteCodeFrom(`  ${CODE}\n`)).toBe(CODE);
    // A shared invitation message with its link, pasted whole.
    expect(
      inviteCodeFrom(`Join Flat 4B on QRZA: https://app.example.com/invite#token=${CODE}\nOr in the app, enter: ${CODE}`),
    ).toBe(CODE);
    expect(inviteCodeFrom(`Join Flat 4B on QRZA. Enter: ${CODE}.`)).toBe(CODE);
  });

  it("takes the last code when there are several", () => {
    const other = CODE.replace("a", "b");
    expect(inviteCodeFrom(`${other} ${CODE}`)).toBe(CODE);
  });

  it("refuses text without a code", () => {
    expect(inviteCodeFrom("hello")).toBeNull();
    expect(inviteCodeFrom(CODE.slice(1))).toBeNull();
    expect(inviteCodeFrom(`${CODE}x`)).toBeNull();
    expect(inviteCodeFrom(`${CODE} ${"y".repeat(2000)}`)).toBeNull();
  });
});

describe("isInvitationPreview", () => {
  const preview = {
    workspace_name: "Flat 4B",
    inviter_name: "Bilal",
    role: "member",
    kind: "link",
    expires_at: "2026-12-25T00:00:00Z",
  };

  it("takes a preview with every field the screen shows", () => {
    expect(isInvitationPreview(preview)).toBe(true);
  });

  it.each([null, "x", { ...preview, role: "owner" }, { ...preview, kind: "other" }, { ...preview, inviter_name: 1 }])(
    "refuses %p",
    (value) => {
      expect(isInvitationPreview(value)).toBe(false);
    },
  );
});
