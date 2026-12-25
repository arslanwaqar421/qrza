import { router } from "expo-router";
import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import { canChange, whyCantAddExpense, whyCantEditExpense } from "../src/api/expenses";
import { canInviteToGroup, type Group, listGroupNames } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import { getGroupWorkspace, type SharedGroup } from "../src/api/sharedGroups";
import { emptyHome } from "./emptyHome";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "bilal@example.com",
    display_name: "Bilal",
    email_verified_at: "2026-12-18T00:00:00Z",
    last_active_workspace_id: null,
    onboarding_completed_at: "2026-12-18T00:00:00Z",
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

const trip: SharedGroup = {
  workspace_id: "w1",
  workspace_name: "Ayesha's personal workspace",
  workspace_status: "active",
  currency: "PKR",
  settlement_policy: "recipient_confirmation",
  group_id: "g1",
  group_name: "Hunza trip",
  group_status: "active",
  shared_by: "Ayesha",
  joined_at: "2026-12-18T00:00:00Z",
  net: "-500.00",
};

const group: Group = {
  id: "g1",
  name: "Hunza trip",
  description: null,
  status: "active",
  created_by: "u2",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  is_manager: false,
};

const people = [
  { user_id: "u2", display_name: "Ayesha", role: "manager", status: "active", joined_at: "2026-12-18T00:00:00Z" },
  { user_id: "u1", display_name: "Bilal", role: "external", status: "active", joined_at: "2026-12-18T00:00:00Z" },
];

const debt = {
  id: "d1",
  group_id: "g1",
  expense_id: "e1",
  expense_title: "Jeep",
  debtor: { id: "u1", display_name: "Bilal" },
  creditor: { id: "u2", display_name: "Ayesha" },
  original: { amount: "500.00", currency: "PKR" },
  current: { amount: "500.00", currency: "PKR" },
  outstanding: { amount: "500.00", currency: "PKR" },
  status: "open",
  created_at: "2026-12-18T00:00:00Z",
  settled_at: null,
};

const page = (data: unknown[]) => ({ data, next_cursor: null });

/** The API as a guest of one group finds it: nothing of the workspace itself. */
function serveGuest(shared: SharedGroup[] = [trip], extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    const what = `${options.method ?? "GET"} ${path}`;
    switch (what) {
      case "GET /me/workspaces":
        return page([]);
      case "GET /me/home":
        return {
          ...emptyHome,
          groups: shared.map((group) => ({
            ...group,
            role: "external",
            image_id: null,
            last_activity_at: group.joined_at,
          })),
        };
      case "GET /me/shared-groups":
        return page(shared);
      case "GET /me/notifications/unread-count":
        return { count: 0, more: false };
      case "GET /workspaces/w1/groups/g1":
        return group;
      case "GET /workspaces/w1/groups/g1/participants":
        return page(people);
      case "GET /workspaces/w1/groups/g1/balances":
        return {
          currency: "PKR",
          items: [
            { user_id: "u2", display_name: "Ayesha", net: "500.00" },
            { user_id: "u1", display_name: "Bilal", net: "-500.00" },
          ],
        };
      case "GET /workspaces/w1/groups/g1/expenses":
      case "GET /workspaces/w1/settlements":
        return page([]);
      case "GET /workspaces/w1/debts":
        return page(options.query?.status === "open" ? [debt] : []);
      case "POST /workspaces/w1/groups/g1/leave":
        return null;
      default:
        throw new ApiError(404, "not_found", null);
    }
  };
}

const asked = () =>
  mockSession.authorized.mock.calls.map(([path, o]) => `${o?.method ?? "GET"} ${path}`);

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("a guest's workspace details", () => {
  it("come from the group shared with them when the workspace isn't theirs", async () => {
    serveGuest();
    expect(await getGroupWorkspace("w1")).toEqual({
      id: "w1",
      name: "Ayesha's personal workspace",
      base_currency: "PKR",
      settlement_policy: "recipient_confirmation",
      status: "active",
      role: "external",
    });
  });

  it("are refused as the API did when nothing there is shared with them", async () => {
    serveGuest([]);
    await expect(getGroupWorkspace("w1")).rejects.toMatchObject({ status: 404 });
  });

  it("are not looked for when the workspace failed for another reason", async () => {
    serveGuest([trip], (path) => {
      if (path === "/workspaces/w1") throw new ApiError(500, "internal_error", null);
      return undefined;
    });
    await expect(getGroupWorkspace("w1")).rejects.toMatchObject({ status: 500 });
    expect(asked()).toEqual(["GET /workspaces/w1"]);
  });

  it("name only the groups shared with them", async () => {
    serveGuest([trip, { ...trip, workspace_id: "w2", group_id: "g9" }]);
    expect(await listGroupNames("w1")).toEqual([
      { id: "g1", name: "Hunza trip", status: "active" },
    ]);
  });
});

describe("what a guest is offered", () => {
  const guest = { status: "active", role: "external", base_currency: "PKR" } as const;
  const mine = {
    status: "active",
    created_by: { id: "u1", display_name: "Bilal" },
    has_completed_settlements: false,
    amount: { amount: "10.00", currency: "PKR" },
  } as const;
  const participants = [{ user_id: "u1", role: "external", status: "active" } as const];

  it("is adding an expense, but never changing one", () => {
    expect(whyCantAddExpense(guest, group, participants, "u1")).toBeNull();
    expect(canChange(mine, "u1", "external", true, true)).toBe(false);
    expect(whyCantEditExpense(mine, "u1", guest, group, participants)).toMatch(/^Guests can't/);
  });

  it("is never inviting others", () => {
    expect(canInviteToGroup(guest, { ...group, is_manager: false })).toBe(false);
  });
});

describe("the Groups tab", () => {
  it("lists the groups shared with the person and opens one", async () => {
    serveGuest();
    await renderRouter("./src/app", { initialUrl: "/groups" });
    expect(await screen.findByText("Shared with you")).toBeOnTheScreen();
    const row = screen.getByLabelText("Hunza trip, Shared by Ayesha, you owe PKR 500");
    await fireEvent.press(row);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1"));
  });

  it("says nothing about sharing when nothing is shared", async () => {
    serveGuest([]);
    await renderRouter("./src/app", { initialUrl: "/groups" });
    expect(await screen.findByText(/No workspaces yet/)).toBeOnTheScreen();
    await waitFor(() => expect(asked()).toContain("GET /me/home"));
    expect(screen.queryByText("Shared with you")).toBeNull();
  });
});

describe("the Groups tab when the API fails", () => {
  it("says it once, and trying again brings both lists back", async () => {
    let fail = true;
    serveGuest([trip], (path) => {
      if (fail && path.startsWith("/me/")) throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await renderRouter("./src/app", { initialUrl: "/groups" });
    expect(await screen.findAllByRole("button", { name: "Try again" })).toHaveLength(1);
    fail = false;
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Hunza trip")).toBeOnTheScreen();
  });
});

describe("a guest's group", () => {
  it("shows balances and the way to settle up, without what guests can't read", async () => {
    serveGuest();
    await renderRouter("./src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByLabelText("You owe Ayesha PKR 500")).toBeOnTheScreen();
    expect(screen.getByText("Settle up")).toBeOnTheScreen();
    expect(screen.getByRole("button", { name: "Add expense" })).toBeOnTheScreen();
    await fireEvent.press(screen.getByRole("button", { name: "Group options" }));
    expect(screen.getByRole("button", { name: "Activity" })).toBeOnTheScreen();
    expect(screen.queryByText("Report")).toBeNull();
    expect(screen.queryByText("Recurring expenses")).toBeNull();
    expect(screen.queryByText("Add people")).toBeNull();
  });

  it("offers to record a payment from Settle up", async () => {
    serveGuest();
    await renderRouter("./src/app", { initialUrl: "/workspaces/w1/settle?groupId=g1" });
    await fireEvent.press(await screen.findByText("Ayesha"));
    expect(await screen.findByText("Record payment")).toBeOnTheScreen();
    expect(screen.getByText("In Hunza trip")).toBeOnTheScreen();
  });

  it("goes home after leaving", async () => {
    serveGuest();
    let buttons: AlertButton[] = [];
    jest.spyOn(Alert, "alert").mockImplementation((_t, _m, given) => {
      buttons = given ?? [];
    });
    await renderRouter("./src/app", { initialUrl: "/" });
    await fireEvent.press(await screen.findByLabelText(/^Hunza trip, Shared by/));
    await fireEvent.press(await screen.findByRole("button", { name: "Group options" }));
    await fireEvent.press(await screen.findByText("Leave group"));
    await act(async () => buttons.find((b) => b.text === "Leave")?.onPress?.());
    await waitFor(() => expect(screen).toHavePathname("/"));
    expect(asked()).toContain("POST /workspaces/w1/groups/g1/leave");
  });

  it("says why they can't leave yet", async () => {
    serveGuest([trip], (path) => {
      if (path.endsWith("/leave")) throw new ApiError(409, "open_balances", null);
      return undefined;
    });
    jest.spyOn(Alert, "alert").mockImplementation((_t, _m, given) => {
      void given?.find((b) => b.text === "Leave")?.onPress?.();
    });
    await renderRouter("./src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Group options" }));
    await fireEvent.press(await screen.findByText("Leave group"));
    await screen.findByText(/Open balances have to be settled/);
  });

  it("opens in place of the workspace, which a notification may point at", async () => {
    serveGuest();
    await renderRouter("./src/app", { initialUrl: "/" });
    await screen.findByText("Hunza trip");
    await act(async () => router.push("/workspaces/w1"));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1"));
  });
});

describe("inviting someone to a group by email", () => {
  const personal = {
    id: "w1",
    type: "personal",
    name: "Personal",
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
  const invitation = {
    id: "i1",
    email: "sana@example.com",
    status: "pending",
    expires_at: "2027-01-01T00:00:00Z",
  };

  function serveOwner(extra?: Handler) {
    const sent: unknown[] = [];
    serveGuest([], (path, options) => {
      const answer = extra?.(path, options);
      if (answer !== undefined) return answer;
      const what = `${options.method ?? "GET"} ${path}`;
      if (what === "GET /workspaces/w1") return personal;
      if (what === "GET /workspaces/w1/groups/g1") return { ...group, is_manager: true };
      if (what === "GET /workspaces/w1/directory") return page([]);
      if (what === "GET /workspaces/w1/groups/g1/invitations") {
        return page(sent.length > 0 ? [invitation] : []);
      }
      if (what === "POST /workspaces/w1/groups/g1/invitations") {
        sent.push(options.body);
        return invitation;
      }
      if (what === "DELETE /workspaces/w1/groups/g1/invitations/i1") {
        sent.length = 0;
        return null;
      }
      return undefined;
    });
    return sent;
  }

  it("works from a personal workspace and shows who is still to answer", async () => {
    const sent = serveOwner();
    await renderRouter("./src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    await fireEvent.changeText(await screen.findByLabelText("Their email"), " sana@example.com ");
    await act(() => fireEvent.press(screen.getByText("Send invitation")));
    expect(sent).toEqual([{ email: "sana@example.com" }]);
    expect(await screen.findByText("Waiting for an answer")).toBeOnTheScreen();
    expect(screen.getByText("sana@example.com")).toBeOnTheScreen();
    // Nobody else is in a personal workspace, so there is no one to look for.
    expect(screen.queryByLabelText("Find a member")).toBeNull();
  });

  it("asks for an email before sending", async () => {
    const sent = serveOwner();
    await renderRouter("./src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    await fireEvent.press(await screen.findByText("Send invitation"));
    expect(await screen.findByText(/Enter their email/)).toBeOnTheScreen();
    expect(sent).toEqual([]);
  });

  it("says why an invitation was refused", async () => {
    serveOwner((path, options) => {
      if (options.method === "POST" && path.endsWith("/invitations")) {
        throw new ApiError(409, "invitation_already_pending", null);
      }
      return undefined;
    });
    await renderRouter("./src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    await fireEvent.changeText(await screen.findByLabelText("Their email"), "sana@example.com");
    await act(() => fireEvent.press(screen.getByText("Send invitation")));
    expect(await screen.findByText(/already been invited/)).toBeOnTheScreen();
  });
});
