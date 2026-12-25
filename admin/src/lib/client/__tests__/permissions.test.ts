import { describe, expect, it } from "vitest";

import {
  canAcceptOwnership,
  canArchiveWorkspace,
  canChangeExpense,
  canControlRecurring,
  canCreateCategory,
  canCreateGroup,
  canEditRecurring,
  canInviteToGroup,
  canOfferOwnership,
  canRecordExpense,
  mayBeOfferedOwnership,
  canEditWorkspace,
  canLeaveWorkspace,
  canManageCategory,
  canManageInvitations,
  canRemoveMember,
  canRestoreWorkspace,
  canRevokeInvitation,
  grantableRoles,
} from "../permissions";
import { workspace } from "./fixtures";

describe("workspace permissions", () => {
  it.each([
    ["owner", true, true],
    ["admin", true, false],
    ["member", false, false],
    ["viewer", false, false],
  ] as const)("%s edits=%s archives=%s", (role, edits, archives) => {
    expect(canEditWorkspace(workspace({ role }))).toBe(edits);
    expect(canArchiveWorkspace(workspace({ role }))).toBe(archives);
  });

  it("never offers archiving a personal workspace", () => {
    expect(canArchiveWorkspace(workspace({ type: "personal", role: "owner" }))).toBe(false);
  });

  it("offers nothing in an archived workspace", () => {
    const archived = workspace({ status: "archived" });
    expect(canEditWorkspace(archived)).toBe(false);
    expect(canArchiveWorkspace(archived)).toBe(false);
  });
});

describe("restore permissions", () => {
  it.each([
    ["owner", true],
    ["admin", false],
    ["member", false],
    ["viewer", false],
  ] as const)("%s restores an archived organization=%s", (role, restores) => {
    expect(canRestoreWorkspace(workspace({ role, status: "archived" }))).toBe(restores);
  });

  it("is not offered for an active or personal workspace", () => {
    expect(canRestoreWorkspace(workspace({ role: "owner" }))).toBe(false);
    expect(canRestoreWorkspace(workspace({ role: "owner", type: "personal", status: "archived" }))).toBe(false);
  });
});

describe("member permissions", () => {
  it("lets the Owner grant admin, member and viewer, never owner", () => {
    expect(grantableRoles(workspace(), "member")).toEqual(["admin", "member", "viewer"]);
    expect(grantableRoles(workspace(), "owner")).toEqual([]);
  });

  it("lets an Admin move people only between member and viewer", () => {
    const ws = workspace({ role: "admin" });
    expect(grantableRoles(ws, "viewer")).toEqual(["member", "viewer"]);
    expect(grantableRoles(ws, "admin")).toEqual([]);
    expect(canRemoveMember(ws, "member")).toBe(true);
    expect(canRemoveMember(ws, "admin")).toBe(false);
  });

  it("gives members and viewers nothing", () => {
    expect(grantableRoles(workspace({ role: "member" }), "viewer")).toEqual([]);
    expect(canRemoveMember(workspace({ role: "member" }), "viewer")).toBe(false);
  });

  it("never removes the Owner and lets everyone else leave an organization", () => {
    expect(canRemoveMember(workspace(), "owner")).toBe(false);
    expect(canLeaveWorkspace(workspace())).toBe(false);
    expect(canLeaveWorkspace(workspace({ role: "member" }))).toBe(true);
    expect(canLeaveWorkspace(workspace({ role: "member", type: "personal" }))).toBe(false);
  });
});

describe("invitation permissions", () => {
  it("manages invitations only as Owner or Admin of an organization", () => {
    expect(canManageInvitations(workspace())).toBe(true);
    expect(canManageInvitations(workspace({ role: "admin" }))).toBe(true);
    expect(canManageInvitations(workspace({ role: "member" }))).toBe(false);
    expect(canManageInvitations(workspace({ type: "personal" }))).toBe(false);
  });

  it("revokes only pending invitations with a role the user could invite as", () => {
    const admin = workspace({ role: "admin" });
    expect(canRevokeInvitation(admin, { role: "member", status: "pending" })).toBe(true);
    expect(canRevokeInvitation(admin, { role: "admin", status: "pending" })).toBe(false);
    expect(canRevokeInvitation(workspace(), { role: "admin", status: "pending" })).toBe(true);
    expect(canRevokeInvitation(workspace(), { role: "member", status: "expired" })).toBe(false);
    expect(canRevokeInvitation(workspace({ status: "archived" }), { role: "member", status: "pending" })).toBe(false);
  });
});

describe("debt write-off", () => {
  const debt = (overrides: { status?: "open" | "partially_settled" | "settled" | "written_off"; debtor?: string; pending?: boolean } = {}) => ({
    status: overrides.status ?? "open",
    debtor: { id: overrides.debtor ?? "u2", display_name: "Sana" },
    settlements: overrides.pending ? [{ status: "pending" }] : [{ status: "completed" }],
  });

  it("is for the Owner on an open or partly paid debt someone else owes", async () => {
    const { canWriteOffDebt } = await import("../permissions");
    expect(canWriteOffDebt(workspace(), debt(), "me", false)).toBe(true);
    expect(canWriteOffDebt(workspace(), debt({ status: "partially_settled" }), "me", false)).toBe(true);
  });

  it.each([
    ["an Admin", workspace({ role: "admin" }), debt(), false],
    ["a Member", workspace({ role: "member" }), debt(), false],
    ["an archived workspace", workspace({ status: "archived" }), debt(), false],
    ["the Owner's own debt", workspace(), debt({ debtor: "me" }), false],
    ["a settled debt", workspace(), debt({ status: "settled" }), false],
    ["a written-off debt", workspace(), debt({ status: "written_off" }), false],
    ["a debt with a pending payment", workspace(), debt({ pending: true }), false],
    ["oversight", workspace(), debt(), true],
  ])("is not offered for %s", async (_label, ws, d, oversight) => {
    const { canWriteOffDebt } = await import("../permissions");
    expect(canWriteOffDebt(ws, d, "me", oversight)).toBe(false);
  });
});

describe("ownership transfer and group invitation permissions", () => {
  it.each([
    ["owner", true, false],
    ["admin", false, true],
    ["member", false, true],
    ["viewer", false, true],
  ] as const)("%s offers=%s may be offered=%s", (role, offers, offered) => {
    expect(canOfferOwnership(workspace({ role }))).toBe(offers);
    expect(mayBeOfferedOwnership(workspace({ role }))).toBe(offered);
  });

  it("never hands over a personal workspace", () => {
    const personal = workspace({ type: "personal", role: "owner" });
    expect(canOfferOwnership(personal)).toBe(false);
    expect(mayBeOfferedOwnership(personal)).toBe(false);
  });

  it("shares a personal workspace's group with guests, as any other's", () => {
    expect(canInviteToGroup(workspace({ type: "personal", role: "owner" }), true)).toBe(true);
  });

  it("lets a guest add expenses and record payments, but change nothing else", () => {
    const guest = workspace({ role: "external" });
    const mine = { status: "active", created_by: { id: "me", display_name: "Me" }, has_completed_settlements: false } as const;
    expect(canRecordExpense(guest)).toBe(true);
    expect(canChangeExpense(guest, mine, "me")).toBe(false);
    expect(canCreateGroup(guest)).toBe(false);
    expect(canCreateCategory(guest)).toBe(false);
    expect(mayBeOfferedOwnership(guest)).toBe(false);
  });

  it("takes no new offer or acceptance in an archived workspace, but still shows a pending one", () => {
    const archived = workspace({ status: "archived" });
    expect(canOfferOwnership(archived)).toBe(false);
    expect(canAcceptOwnership(archived)).toBe(false);
    expect(mayBeOfferedOwnership({ ...archived, role: "admin" })).toBe(true);
    expect(canAcceptOwnership(workspace())).toBe(true);
  });

  it("lets only a group's managers invite outside people", () => {
    expect(canInviteToGroup(workspace({ role: "member" }), true)).toBe(true);
    expect(canInviteToGroup(workspace({ role: "owner" }), false)).toBe(false);
    // A creator demoted to Viewer keeps is_manager but manages nothing.
    expect(canInviteToGroup(workspace({ role: "viewer" }), true)).toBe(false);
  });

  it.each([
    ["owner", "active", true],
    ["admin", "active", true],
    ["member", "active", false],
    ["viewer", "active", false],
    ["owner", "archived", false],
  ] as const)("%s in a %s workspace manages categories=%s", (role, status, manages) => {
    expect(canManageCategory(workspace({ role, status }))).toBe(manages);
  });
});

describe("recurring expense permissions", () => {
  const mine = { status: "active", created_by: "me" } as const;
  const theirs = { status: "paused", created_by: "u2" } as const;

  it("lets only the creator edit, and the creator, an Owner or an Admin control", () => {
    const member = workspace({ role: "member" });
    expect(canEditRecurring(member, mine, "me")).toBe(true);
    expect(canControlRecurring(member, mine, "me")).toBe(true);
    expect(canControlRecurring(member, theirs, "me")).toBe(false);
    for (const role of ["owner", "admin"] as const) {
      expect(canEditRecurring(workspace({ role }), theirs, "me")).toBe(false);
      expect(canControlRecurring(workspace({ role }), theirs, "me")).toBe(true);
    }
  });

  it("offers nothing to a Viewer, in an archived workspace or once ended", () => {
    for (const ws of [workspace({ role: "viewer" }), workspace({ status: "archived" })]) {
      expect(canEditRecurring(ws, mine, "me")).toBe(false);
      expect(canControlRecurring(ws, mine, "me")).toBe(false);
    }
    const ended = { status: "ended", created_by: "me" } as const;
    expect(canEditRecurring(workspace(), ended, "me")).toBe(false);
    expect(canControlRecurring(workspace(), ended, "me")).toBe(false);
  });
});
