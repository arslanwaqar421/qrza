import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { Group } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { Participant } from "../src/api/participants";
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
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

function workspaceAs(role: Role): Workspace {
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
  };
}

const trip: Group = {
  id: "g1",
  name: "Hunza trip",
  description: null,
  status: "active",
  created_by: "u1",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  is_manager: true,
};

const person = (user_id: string, display_name: string, role: Participant["role"]) => ({
  user_id,
  display_name,
  role,
  status: "active" as const,
  joined_at: "2026-12-18T00:00:00Z",
});

const participants = [person("u1", "Ayesha", "manager"), person("u3", "Sana", "member")];
let roster: Participant[] = participants;
const withAnotherManager = [...participants, person("u2", "Bilal", "manager")];
let balances = {
  currency: "PKR",
  items: [
    { user_id: "u1", display_name: "Ayesha", net: "1500.00" },
    { user_id: "u3", display_name: "Sana", net: "-1500.00" },
    { user_id: "u9", display_name: null, net: "0.00" },
  ],
};

function serve(group: Group, extra?: Handler, role: Role = "member") {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (!options.method) {
      if (path === "/workspaces/w1") return workspaceAs(role);
      if (path === "/workspaces/w1/groups/g1") return group;
      if (path === "/workspaces/w1/groups/g1/participants") {
        return { data: roster, next_cursor: null };
      }
      if (path === "/workspaces/w1/groups/g1/balances") return balances;
      if (path === "/workspaces/w1/groups/g1/expenses") return { data: [], next_cursor: null };
      if (path === "/workspaces/w1/settlements") return { data: [], next_cursor: null };
      if (path === "/workspaces/w1/directory") {
        return {
          data: [
            { id: "u1", display_name: "Ayesha", role: "owner" },
            { id: "u3", display_name: "Sana", role: "member" },
            { id: "u4", display_name: "Omar", role: "viewer" },
          ],
          next_cursor: null,
        };
      }
      if (path === "/workspaces/w1/groups") return { data: [group], next_cursor: null };
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

async function pressDestructive(alert: jest.SpyInstance) {
  const buttons = alert.mock.calls[0][2] as AlertButton[];
  await act(async () => {
    await buttons.find((b) => b.style === "destructive")?.onPress?.();
  });
}

const baseBalances = balances;

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
  roster = participants;
  balances = baseBalances;
});

const requested = (path: string) =>
  mockSession.authorized.mock.calls.some((call) => call[0] === path);

async function openPeople() {
  await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
  await fireEvent.press(await screen.findByRole("tab", { name: "People" }));
}

async function openOptions() {
  await fireEvent.press(screen.getByRole("button", { name: "Group options" }));
}

describe("group people and balances", () => {
  it("shows who owes and who gets back, in the group's currency", async () => {
    serve(trip);
    await openPeople();
    expect(await screen.findByLabelText("You, Manager, get back PKR 1,500")).toBeTruthy();
    expect(screen.getByLabelText("Sana, Member, owes PKR 1,500")).toBeTruthy();
    // Someone who left with nothing open has no line.
    expect(screen.queryByText("Former participant")).toBeNull();
  });

  it("still shows someone who left with a balance open", async () => {
    balances = {
      currency: "PKR",
      items: [{ user_id: "u9", display_name: null, net: "-20.00" }],
    };
    serve(trip);
    await openPeople();
    expect(
      await screen.findByLabelText("Former participant, No longer in the group, owes PKR 20"),
    ).toBeTruthy();
  });

  it("says a balance is unavailable when its amount can't be read", async () => {
    balances = {
      currency: "PKR",
      items: [{ user_id: "u3", display_name: "Sana", net: "1e3" }],
    };
    serve(trip);
    await openPeople();
    expect(await screen.findByLabelText("Sana, Member, Balance unavailable")).toBeTruthy();
  });

  it("doesn't let a manager press their own row", async () => {
    serve(trip);
    await openPeople();
    const sana = await screen.findByRole("button", { name: /Sana/ });
    expect(sana.props.accessibilityHint).toBe("Removes them from the group");
    expect(screen.queryByRole("button", { name: /^You,/ })).toBeNull();
  });

  it("doesn't offer removing an Owner or Admin to a manager who is a workspace Member", async () => {
    roster = withAnotherManager;
    serve(trip, undefined, "member");
    await openPeople();
    expect(await screen.findByRole("button", { name: /Sana/ })).toBeTruthy();
    expect(screen.getByLabelText(/^Bilal, Manager/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Bilal/ })).toBeNull();
  });

  it("lets an Owner or Admin remove another manager", async () => {
    roster = withAnotherManager;
    serve(trip, undefined, "owner");
    await openPeople();
    expect(await screen.findByRole("button", { name: /Bilal/ })).toBeTruthy();
  });

  it("keeps the group shown when balances fail to load", async () => {
    let fail = true;
    serve(trip, (path) => {
      if (path.endsWith("/balances") && fail) throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await openPeople();
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByText("Hunza trip")).toBeTruthy();
    fail = false;
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Sana, Member, owes PKR 1,500")).toBeTruthy();
  });

  it("lets a manager remove someone after confirming", async () => {
    serve(trip, (path, options) => (options.method === "DELETE" ? null : undefined));
    const alert = jest.spyOn(Alert, "alert");
    await openPeople();
    await fireEvent.press(await screen.findByRole("button", { name: /Sana/ }));
    await pressDestructive(alert);
    expect(mockSession.authorized).toHaveBeenCalledWith(
      "/workspaces/w1/groups/g1/participants/u3",
      { method: "DELETE" },
    );
  });

  it("doesn't let non-managers remove or add people", async () => {
    serve({ ...trip, is_manager: false });
    await openPeople();
    expect(await screen.findByLabelText("Sana, Member, owes PKR 1,500")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Sana/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add people" })).toBeNull();
    await openOptions();
    expect(screen.queryByRole("button", { name: "Add people" })).toBeNull();
    expect(screen.getByRole("button", { name: "Leave group" })).toBeTruthy();
  });

  it("doesn't let the only manager leave, and says why", async () => {
    serve(trip);
    await openPeople();
    await screen.findByLabelText(/^Sana/);
    await openOptions();
    expect(
      await screen.findByText(
        "You're the only manager, so you can't leave yet. Another manager is needed first: add a workspace Owner or Admin to the group.",
      ),
    ).toBeTruthy();
    const leave = screen.getByRole("button", { name: "Leave group" });
    expect(leave.props.accessibilityState).toEqual(expect.objectContaining({ disabled: true }));
  });

  it("explains why the last manager can't leave when the server refuses", async () => {
    roster = withAnotherManager;
    serve(trip, (path, options) => {
      if (options.method === "POST") throw new ApiError(409, "last_manager", "detail");
      return undefined;
    });
    const alert = jest.spyOn(Alert, "alert");
    await openPeople();
    await screen.findByLabelText(/^Bilal/);
    await openOptions();
    await fireEvent.press(await screen.findByRole("button", { name: "Leave group" }));
    await pressDestructive(alert);
    expect(
      await screen.findByText("The group needs another manager before its last manager leaves."),
    ).toBeTruthy();
  });

  it("leaves after confirming and returns to the workspace", async () => {
    roster = withAnotherManager;
    serve(trip, (path, options) =>
      path === "/workspaces/w1/groups/g1/leave" && options.method === "POST" ? null : undefined,
    );
    const alert = jest.spyOn(Alert, "alert");
    await openPeople();
    await screen.findByLabelText(/^Bilal/);
    await openOptions();
    await fireEvent.press(await screen.findByRole("button", { name: "Leave group" }));
    expect(alert.mock.calls[0][1]).toContain("settled or written off first");
    await pressDestructive(alert);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1"));
  });
});

describe("adding people", () => {
  it("searches the workspace directory by name", async () => {
    let answer: (page: unknown) => void = () => {};
    const nobody = new Promise((resolve) => {
      answer = resolve;
    });
    serve(trip, (path, options) => {
      if (path === "/workspaces/w1/directory" && options.query?.q === "zara") {
        return { data: [{ id: "u9", display_name: "Zara", role: "viewer" }], next_cursor: null };
      }
      if (path === "/workspaces/w1/directory" && options.query?.q === "nobody") return nobody;
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    const search = await screen.findByLabelText("Find a member");
    await fireEvent.changeText(search, " zara ");
    await fireEvent(search, "submitEditing");
    expect(await screen.findByText("Zara")).toBeTruthy();
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/directory", {
      query: { q: "zara", limit: 100 },
      signal: expect.anything(),
    });
    await fireEvent.changeText(search, "nobody");
    await fireEvent(search, "submitEditing");
    expect(await screen.findByText("Searching…")).toBeTruthy();
    expect(screen.getByText("Zara")).toBeTruthy();
    await act(async () => answer({ data: [], next_cursor: null }));
    expect(await screen.findByText("No one else matches that name.")).toBeTruthy();
    expect(screen.queryByText("Searching…")).toBeNull();
  });

  it("offers only workspace members not yet in the group, and adds one", async () => {
    serve(trip, (path, options) =>
      path === "/workspaces/w1/groups/g1/participants" && options.method === "POST"
        ? person("u4", "Omar", "viewer")
        : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    const omar = await screen.findByRole("button", { name: /Omar/ });
    expect(omar.props.accessibilityHint).toBe("Adds them to the group");
    expect(screen.queryByText("Sana")).toBeNull();
    await fireEvent.press(omar);
    expect(await screen.findByText("Added")).toBeTruthy();
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/groups/g1/participants", {
      method: "POST",
      body: { user_id: "u4" },
    });
  });

  it("shows the app's words when adding is refused", async () => {
    serve(trip, (path, options) => {
      if (options.method === "POST") throw new ApiError(409, "not_workspace_member", "x");
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    await fireEvent.press(await screen.findByRole("button", { name: /Omar/ }));
    expect(
      await screen.findByText("Only members of this workspace can be added to a group."),
    ).toBeTruthy();
  });

  it("says an archived group takes no one, without listing people", async () => {
    serve({ ...trip, status: "archived" });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    expect(
      await screen.findByText("The group is archived, so no one can be added."),
    ).toBeTruthy();
    expect(requested("/workspaces/w1/directory")).toBe(false);
    expect(requested("/workspaces/w1/groups/g1/participants")).toBe(false);
  });

  it("says an archived workspace takes no one", async () => {
    serve(trip, (path, options) =>
      path === "/workspaces/w1" && !options.method
        ? { ...workspaceAs("member"), status: "archived" }
        : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    expect(
      await screen.findByText("The workspace is archived, so no one can be added."),
    ).toBeTruthy();
  });

  it("tells someone who doesn't manage the group, without listing people", async () => {
    serve({ ...trip, is_manager: false });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/add-people" });
    expect(await screen.findByText("Only the group's managers can add people.")).toBeTruthy();
    expect(requested("/workspaces/w1/directory")).toBe(false);
  });
});
