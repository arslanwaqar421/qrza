import type { RequestOptions } from "../src/api/http";
import {
  acceptTransfer,
  canAcceptOwnership,
  cancelTransfer,
  canOfferOwnership,
  declineTransfer,
  getPendingTransfer,
  mayBeOfferedOwnership,
  offerOwnership,
  personName,
} from "../src/api/ownershipTransfers";
import type { Workspace } from "../src/api/workspaces";

const mockAuthorized = jest.fn(async (_path: string, _options?: RequestOptions) => ({
  transfer: null,
}));
jest.mock("../src/auth/session", () => ({
  session: {
    authorized: (path: string, options?: RequestOptions) => mockAuthorized(path, options),
  },
}));

const base = "/workspaces/w1/ownership-transfers";

afterEach(() => mockAuthorized.mockClear());

describe("ownership transfer calls", () => {
  it("offers to a member", async () => {
    await offerOwnership("w1", "u2");
    expect(mockAuthorized).toHaveBeenCalledWith(base, {
      method: "POST",
      body: { to_user_id: "u2" },
    });
  });

  it("reads the pending offer", async () => {
    await expect(getPendingTransfer("w1")).resolves.toBeNull();
    expect(mockAuthorized).toHaveBeenCalledWith(`${base}/pending`, { signal: undefined });
  });

  it.each([
    ["accept", acceptTransfer],
    ["decline", declineTransfer],
    ["cancel", cancelTransfer],
  ])("posts to %s", async (action, call) => {
    await call("w1", "t1");
    expect(mockAuthorized).toHaveBeenCalledWith(`${base}/t1/${action}`, { method: "POST" });
  });

  it("refuses an id that would change the path", () => {
    expect(() => offerOwnership("..", "u2")).toThrow("invalid path segment");
    expect(() => acceptTransfer("w1", "..")).toThrow("invalid path segment");
  });
});

describe("what to offer", () => {
  const workspace = (role: Workspace["role"], extra: Partial<Workspace> = {}) =>
    ({ type: "organization", status: "active", role, ...extra }) as Workspace;

  it("lets only the Owner of an active organization workspace offer", () => {
    expect(canOfferOwnership(workspace("owner"))).toBe(true);
    expect(canOfferOwnership(workspace("admin"))).toBe(false);
    expect(canOfferOwnership(workspace("owner", { status: "archived" }))).toBe(false);
    expect(canOfferOwnership(workspace("owner", { type: "personal" }))).toBe(false);
  });

  it("lets anyone but the Owner of an organization workspace be offered it", () => {
    for (const role of ["admin", "member", "viewer"] as const) {
      expect(mayBeOfferedOwnership(workspace(role))).toBe(true);
    }
    expect(mayBeOfferedOwnership(workspace("owner"))).toBe(false);
    expect(mayBeOfferedOwnership(workspace("member", { type: "personal" }))).toBe(false);
  });

  it("accepts only in an active workspace", () => {
    expect(canAcceptOwnership(workspace("member"))).toBe(true);
    expect(canAcceptOwnership(workspace("member", { status: "archived" }))).toBe(false);
  });

  it("names a person without a display name", () => {
    expect(personName({ id: "u9", display_name: null })).toBe("A former member");
  });
});
