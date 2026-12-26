import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { AccessibilityInfo, Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { Member } from "../src/api/members";
import type { OwnershipTransfer } from "../src/api/ownershipTransfers";
import type { Role, Workspace } from "../src/api/workspaces";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: null,
    last_active_workspace_id: null,
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  updateUser: jest.fn(),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({ session: mockSession }));

const PENDING = "/workspaces/w1/ownership-transfers/pending";
const OFFERS = "/workspaces/w1/ownership-transfers";

function workspaceAs(role: Role, extra: Partial<Workspace> = {}): Workspace {
  return {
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
    role,
    currency_locked: false,
    ...extra,
  };
}

const member = (id: string, display_name: string, role: Role): Member => ({
  id,
  display_name,
  role,
  status: "active",
  joined_at: "2026-12-18T00:00:00Z",
});

/** From u2 (Bilal) to u1, the signed-in person, unless told otherwise. */
function offer(extra: Partial<OwnershipTransfer> = {}): OwnershipTransfer {
  return {
    id: "t1",
    workspace_id: "w1",
    from_user: { id: "u2", display_name: "Bilal" },
    to_user: { id: "u1", display_name: "Ayesha" },
    status: "pending",
    expires_at: "2026-12-31T12:00:00Z",
    created_at: "2026-12-24T12:00:00Z",
    responded_at: null,
    ...extra,
  };
}

const myOffer = () =>
  offer({
    from_user: { id: "u1", display_name: "Ayesha" },
    to_user: { id: "u3", display_name: "Sana" },
  });

const people = [member("u1", "Ayesha", "owner"), member("u3", "Sana", "member")];

/** A small server: `world` is read on every request, so a test can change it. */
function serve(
  world: { workspace: Workspace; transfer: OwnershipTransfer | null; members?: Member[] },
  extra?: Handler,
) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces/w1" && !options.method) return world.workspace;
    if (path === "/workspaces/w1/members" && !options.method) {
      return { data: world.members ?? people, next_cursor: null };
    }
    if (path === PENDING) return { transfer: world.transfer };
    if (path === "/me/active-workspace") return null;
    if (path === "/workspaces/w1/groups") return { data: [], next_cursor: null };
    if (path === "/workspaces/w1/dashboard") {
      return {
        currency: "PKR",
        outstanding: { owed_to_me: "0.00", i_owe: "0.00", net: "0.00" },
        pending_to_confirm: 0,
        pending_awaiting: 0,
        recent_activity: [],
      };
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const posts = () => mockSession.authorized.mock.calls.filter(([, o]) => o?.method === "POST");

async function confirm(alert: jest.SpyInstance, text: string) {
  const buttons = alert.mock.calls.at(-1)?.[2] as AlertButton[];
  await act(async () => {
    await buttons.find((b) => b.text === text)?.onPress?.();
  });
}

const openOwner = () => renderRouter("src/app", { initialUrl: "/workspaces/w1/ownership" });
const openHome = () => renderRouter("src/app", { initialUrl: "/workspaces/w1" });

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("the Owner", () => {
  it("reaches the screen from Members", async () => {
    serve({ workspace: workspaceAs("owner"), transfer: null });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members" });
    await fireEvent.press(await screen.findByRole("button", { name: "Transfer ownership" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/ownership"));
  });

  it("has no button on Members for anyone else", async () => {
    serve({ workspace: workspaceAs("admin"), transfer: null });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members" });
    expect(await screen.findByText("Sana")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Transfer ownership" })).toBeNull();
  });

  it("offers ownership after confirming, once", async () => {
    const world = { workspace: workspaceAs("owner"), transfer: null as OwnershipTransfer | null };
    serve(world, (path, options) => {
      if (path !== OFFERS || options.method !== "POST") return undefined;
      world.transfer = myOffer();
      return world.transfer;
    });
    const alert = jest.spyOn(Alert, "alert");
    await openOwner();
    expect(await screen.findByText(/The offer lasts 7 days/)).toBeTruthy();
    expect(screen.queryByRole("radio", { name: "Ayesha" })).toBeNull();
    await fireEvent.press(screen.getByRole("radio", { name: "Sana" }));
    await fireEvent.press(screen.getByRole("button", { name: "Offer ownership" }));
    expect(alert.mock.calls[0][0]).toBe("Offer ownership of Flat 4B to Sana?");
    // Dismissed: nothing is sent.
    expect(posts()).toHaveLength(0);
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      const press = buttons.find((b) => b.text === "Offer")?.onPress;
      press?.();
      press?.();
    });
    expect(posts()).toEqual([[OFFERS, { method: "POST", body: { to_user_id: "u3" } }]]);
    expect(await screen.findByText(/You offered ownership to Sana.*expires on/)).toBeTruthy();
    expect(screen.queryByRole("radio", { name: "Sana" })).toBeNull();
  });

  it("cancels the pending offer after confirming", async () => {
    const world = {
      workspace: workspaceAs("owner"),
      transfer: myOffer() as OwnershipTransfer | null,
    };
    serve(world, (path, options) => {
      if (path !== `${OFFERS}/t1/cancel` || options.method !== "POST") return undefined;
      world.transfer = null;
      return offer({ status: "cancelled" });
    });
    const alert = jest.spyOn(Alert, "alert");
    await openOwner();
    await fireEvent.press(await screen.findByRole("button", { name: "Cancel offer" }));
    await confirm(alert, "Cancel offer");
    expect(await screen.findByRole("radio", { name: "Sana" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel offer" })).toBeNull();
  });

  it("can cancel, but not offer, in an archived workspace", async () => {
    const workspace = workspaceAs("owner", { status: "archived" });
    serve({ workspace, transfer: myOffer() });
    await openOwner();
    expect(await screen.findByRole("button", { name: "Cancel offer" })).toBeTruthy();
  });

  it("makes no new offer in an archived workspace", async () => {
    serve({ workspace: workspaceAs("owner", { status: "archived" }), transfer: null });
    await openOwner();
    expect(await screen.findByText(/archived, so ownership can't be offered/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Offer ownership" })).toBeNull();
  });

  it("is told to invite someone when there is no other member", async () => {
    serve({ workspace: workspaceAs("owner"), transfer: null, members: [people[0]] });
    await openOwner();
    expect(await screen.findByText(/Invite someone first/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Offer ownership" })).toBeNull();
  });

  it("re-reads the offer and says why after a 409", async () => {
    const world = {
      workspace: workspaceAs("owner"),
      transfer: myOffer() as OwnershipTransfer | null,
    };
    serve(world, (_path, options) => {
      if (options.method !== "POST") return undefined;
      world.transfer = null;
      throw new ApiError(409, "transfer_not_pending", "detail");
    });
    const alert = jest.spyOn(Alert, "alert");
    const announce = jest.spyOn(AccessibilityInfo, "announceForAccessibility");
    await openOwner();
    await fireEvent.press(await screen.findByRole("button", { name: "Cancel offer" }));
    await confirm(alert, "Cancel offer");
    const message = "This ownership offer has already been answered, cancelled or expired.";
    expect(await screen.findByText(message)).toBeTruthy();
    expect(announce).toHaveBeenCalledWith(message);
    expect(await screen.findByRole("radio", { name: "Sana" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel offer" })).toBeNull();
  });

  it("explains the screen to anyone else, without asking for the offer", async () => {
    serve({ workspace: workspaceAs("admin"), transfer: null });
    await openOwner();
    expect(await screen.findByText(/Only the Owner of an organization workspace/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Offer ownership" })).toBeNull();
    expect(mockSession.authorized).not.toHaveBeenCalledWith(PENDING, expect.anything());
  });
});

describe("the person offered", () => {
  it("accepts after confirming and then sees the Owner's role", async () => {
    const world = {
      workspace: workspaceAs("member"),
      transfer: offer() as OwnershipTransfer | null,
    };
    serve(world, (path, options) => {
      if (path !== `${OFFERS}/t1/accept` || options.method !== "POST") return undefined;
      world.workspace = workspaceAs("owner");
      world.transfer = null;
      return offer({ status: "accepted" });
    });
    const alert = jest.spyOn(Alert, "alert");
    await openHome();
    expect(await screen.findByText(/^Bilal offered you ownership.*expires on/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Workspace settings" })).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Accept ownership" }));
    expect(posts()).toHaveLength(0);
    await confirm(alert, "Accept");
    expect(await screen.findByRole("button", { name: "Workspace settings" })).toBeTruthy();
    expect(screen.getByText("Owner")).toBeTruthy();
    expect(screen.queryByText(/offered you ownership/)).toBeNull();
  });

  it("declines after confirming", async () => {
    const world = {
      workspace: workspaceAs("member"),
      transfer: offer({ from_user: { id: "u2", display_name: null } }) as OwnershipTransfer | null,
    };
    serve(world, (path, options) => {
      if (path !== `${OFFERS}/t1/decline` || options.method !== "POST") return undefined;
      world.transfer = null;
      return offer({ status: "declined" });
    });
    const alert = jest.spyOn(Alert, "alert");
    await openHome();
    expect(await screen.findByText(/^A former member offered you/)).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Decline" }));
    await confirm(alert, "Decline");
    await waitFor(() => expect(screen.queryByText(/offered you ownership/)).toBeNull());
    expect(posts()).toHaveLength(1);
  });

  it("can only decline in an archived workspace", async () => {
    serve({ workspace: workspaceAs("member", { status: "archived" }), transfer: offer() });
    await openHome();
    expect(await screen.findByRole("button", { name: "Decline" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept ownership" })).toBeNull();
  });

  it("keeps the message when the offer is gone after a 404", async () => {
    const world = {
      workspace: workspaceAs("member"),
      transfer: offer() as OwnershipTransfer | null,
    };
    serve(world, (_path, options) => {
      if (options.method !== "POST") return undefined;
      world.transfer = null;
      throw new ApiError(404, "transfer_not_found", "detail");
    });
    const alert = jest.spyOn(Alert, "alert");
    await openHome();
    await fireEvent.press(await screen.findByRole("button", { name: "Accept ownership" }));
    await confirm(alert, "Accept");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Decline" })).toBeNull());
    expect(screen.getByText(/couldn't find that ownership offer/)).toBeTruthy();
  });

  it("shows no card for an offer made to someone else", async () => {
    const world = { workspace: workspaceAs("admin"), transfer: myOffer() };
    serve(world);
    await openHome();
    expect(await screen.findByRole("button", { name: "Members" })).toBeTruthy();
    expect(screen.queryByText(/offered you ownership/)).toBeNull();
  });

  it("leaves the rest of the screen working when the offer can't be read", async () => {
    serve({ workspace: workspaceAs("member"), transfer: offer() }, (path) => {
      if (path === PENDING) throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await openHome();
    expect(await screen.findByRole("button", { name: "Members" })).toBeTruthy();
    expect(screen.getByText("All settled up")).toBeTruthy();
    expect(screen.queryByText(/offered you ownership/)).toBeNull();
    expect(screen.queryByText(/QRZA is busy/)).toBeNull();
  });

  it.each([
    ["the Owner", workspaceAs("owner")],
    ["a personal workspace", workspaceAs("member", { type: "personal" })],
  ])("does not ask for an offer for %s", async (_who, workspace) => {
    serve({ workspace, transfer: null });
    await openHome();
    expect(await screen.findByText("All settled up")).toBeTruthy();
    expect(mockSession.authorized).not.toHaveBeenCalledWith(PENDING, expect.anything());
  });
});
