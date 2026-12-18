import { describe, expect, it } from "vitest";

import {
  canArchiveWorkspace,
  canEditWorkspace,
  canLeaveWorkspace,
  canManageInvitations,
  canRemoveMember,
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
