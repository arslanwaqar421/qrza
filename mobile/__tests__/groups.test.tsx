import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError, TooManyItemsError } from "../src/api/errors";
import {
  canCreateGroup,
  canManageGroup,
  canRestoreGroup,
  type Group,
  groupChangesFrom,
  listGroups,
} from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { Role, Workspace } from "../src/api/workspaces";
import { descriptionError, nameError } from "../src/data/textRules";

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
// A getter, because the API modules import the session before this file's consts run.
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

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

const trip: Group = {
  id: "g1",
  name: "Hunza trip",
  description: "Jeep and hotel",
  status: "active",
  created_by: "u1",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  is_manager: true,
};

const DASHBOARD = {
  currency: "PKR",
  outstanding: { owed_to_me: "0.00", i_owe: "0.00", net: "0.00" },
  pending_to_confirm: 0,
  pending_awaiting: 0,
  recent_activity: [],
};

function serve(workspace: Workspace, groups: Group[], extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (!options.method) {
      if (path === "/workspaces/w1") return workspace;
      if (path === "/workspaces/w1/dashboard") return DASHBOARD;
      if (path === "/workspaces/w1/groups") return { data: groups, next_cursor: null };
      const match = /^\/workspaces\/w1\/groups\/([^/]+)$/.exec(path);
      if (match) {
        const found = groups.find((g) => g.id === match[1]);
        if (!found) throw new ApiError(404, "not_found", null);
        return found;
      }
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

type Fiber = { memoizedProps?: { onPress?: () => void }; return: Fiber | null };

/** The nearest onPress above a host element, as RNTL's own fireEvent finds it. */
function pressHandler(element: unknown): () => void {
  let fiber = (element as { unstable_fiber: Fiber | null }).unstable_fiber;
  while (fiber && !fiber.memoizedProps?.onPress) fiber = fiber.return;
  if (!fiber?.memoizedProps?.onPress) throw new Error("no onPress handler");
  return fiber.memoizedProps.onPress;
}

const posted = (method: string) =>
  mockSession.authorized.mock.calls.find(([, o]) => o?.method === method);

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("groups API and rules", () => {
  it("follows pages of groups", async () => {
    let calls = 0;
    mockApi.handler = (_path, options) => {
      calls += 1;
      return options.query?.cursor === undefined
        ? { data: [trip], next_cursor: "c1" }
        : { data: [{ ...trip, id: "g2" }], next_cursor: null };
    };
    const found = await listGroups("w/1");
    expect(found.map((g) => g.id)).toEqual(["g1", "g2"]);
    expect(calls).toBe(2);
    expect(mockSession.authorized.mock.calls[0][0]).toBe("/workspaces/w%2F1/groups");
    // The first page asks for no cursor; the next one starts where the server said.
    expect(mockSession.authorized.mock.calls[0][1]?.query).toEqual({ limit: 100 });
    expect(mockSession.authorized.mock.calls[1][1]?.query).toEqual({ limit: 100, cursor: "c1" });
  });

  it("stops after 20 pages with an error when the next page never ends", async () => {
    mockApi.handler = (_path, options) => ({
      data: [{ ...trip, id: `g${String(options.query?.cursor)}` }],
      next_cursor: `${String(options.query?.cursor ?? "")}x`,
    });
    await expect(listGroups("w1")).rejects.toBeInstanceOf(TooManyItemsError);
    expect(mockSession.authorized).toHaveBeenCalledTimes(20);
  });

  it("offers group actions by role", () => {
    expect(canCreateGroup(workspaceAs("member"))).toBe(true);
    expect(canCreateGroup(workspaceAs("viewer"))).toBe(false);
    expect(canCreateGroup(workspaceAs("owner", { status: "archived" }))).toBe(false);
    expect(canManageGroup(workspaceAs("member"), trip)).toBe(true);
    expect(canManageGroup(workspaceAs("owner"), { ...trip, is_manager: false })).toBe(false);
    expect(canManageGroup(workspaceAs("viewer"), trip)).toBe(false);
    expect(canManageGroup(workspaceAs("member"), { ...trip, status: "archived" })).toBe(false);
  });

  it("offers restoring an archived group to its managers only", () => {
    const shelved: Group = { ...trip, status: "archived" };
    expect(canRestoreGroup(workspaceAs("member"), shelved)).toBe(true);
    expect(canRestoreGroup(workspaceAs("member"), trip)).toBe(false);
    expect(canRestoreGroup(workspaceAs("owner"), { ...shelved, is_manager: false })).toBe(false);
    expect(canRestoreGroup(workspaceAs("viewer"), shelved)).toBe(false);
    expect(canRestoreGroup(workspaceAs("owner", { status: "archived" }), shelved)).toBe(false);
  });

  it("sends only changed fields", () => {
    expect(groupChangesFrom(trip, { name: "Hunza trip", description: "Jeep and hotel" })).toEqual(
      {},
    );
    expect(groupChangesFrom(trip, { name: " Skardu ", description: " " })).toEqual({
      name: "Skardu",
      description: null,
    });
  });

  it("checks names like the API", () => {
    expect(nameError("  ", 80)).toBe("Enter a name.");
    expect(nameError("a".repeat(81), 80)).toBe("Use at most 80 characters.");
    expect(nameError("😀".repeat(80), 80)).toBeUndefined();
    expect(nameError("bad\u200bname", 80)).toBe("Remove hidden or control characters.");
    expect(descriptionError("two\nlines", 500)).toBe("Use one line, without hidden characters.");
  });
});

describe("groups on the workspace screen", () => {
  it("lists groups and opens one", async () => {
    serve(workspaceAs("member"), [trip]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    await fireEvent.press(await screen.findByRole("button", { name: /Hunza trip/ }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1"));
    expect(await screen.findByText("Jeep and hotel")).toBeTruthy();
  });

  it("keeps the workspace usable when groups fail to load", async () => {
    let fail = true;
    serve(workspaceAs("member"), [trip], (path, options) => {
      if (path === "/workspaces/w1/groups" && !options.method && fail) {
        throw new ApiError(503, "service_unavailable", null);
      }
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByText("Flat 4B")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Members" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Hunza trip/ })).toBeNull();
    fail = false;
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: /Hunza trip/ })).toBeTruthy();
    expect(screen.queryByText("QRZA is busy right now. Try again shortly.")).toBeNull();
    const workspaceLoads = mockSession.authorized.mock.calls.filter(
      ([path]) => path === "/workspaces/w1",
    );
    expect(workspaceLoads).toHaveLength(1);
  });

  it("doesn't offer a new group to Viewers", async () => {
    serve(workspaceAs("viewer"), []);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    expect(await screen.findByText("You're not in any groups here yet.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New group" })).toBeNull();
  });
});

describe("new group", () => {
  it("creates a group and opens it", async () => {
    const created = { ...trip, id: "g9", name: "Rent", description: null };
    serve(workspaceAs("member"), [trip, created], (path, options) =>
      path === "/workspaces/w1/groups" && options.method === "POST" ? created : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/new" });
    await fireEvent.press(screen.getByRole("button", { name: "Create group" }));
    expect(await screen.findByText("Enter a name.")).toBeTruthy();
    expect(posted("POST")).toBeUndefined();
    await fireEvent.changeText(screen.getByLabelText("Name"), " Rent ");
    await fireEvent.press(screen.getByRole("button", { name: "Create group" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g9"));
    expect(posted("POST")?.[1]?.body).toEqual({ name: "Rent", description: null });
  });

  it("sends one request when Create group is pressed twice", async () => {
    const created = { ...trip, id: "g9", name: "Rent", description: null };
    let answer: (group: Group) => void = () => {};
    const pending = new Promise<Group>((resolve) => {
      answer = resolve;
    });
    serve(workspaceAs("member"), [trip, created], (path, options) =>
      path === "/workspaces/w1/groups" && options.method === "POST" ? pending : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/new" });
    await fireEvent.changeText(screen.getByLabelText("Name"), "Rent");
    // Two RNTL presses in flight overlap their act() scopes, so call the button's handler
    // twice inside one act, before React re-renders it as busy.
    const onPress = pressHandler(screen.getByRole("button", { name: "Create group" }));
    await act(async () => {
      onPress();
      onPress();
    });
    expect(mockSession.authorized.mock.calls.filter(([, o]) => o?.method === "POST")).toHaveLength(
      1,
    );
    await act(async () => answer(created));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g9"));
  });

  it("shows the app's words when creating is refused", async () => {
    serve(workspaceAs("member"), [], (path, options) => {
      if (options.method === "POST") throw new ApiError(409, "workspace_archived", "detail");
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/new" });
    await fireEvent.changeText(screen.getByLabelText("Name"), "Rent");
    await fireEvent.press(screen.getByRole("button", { name: "Create group" }));
    expect(
      await screen.findByText("This workspace is archived, so it can't be changed."),
    ).toBeTruthy();
  });
});

describe("group settings", () => {
  it("is offered only to the group's managers", async () => {
    serve(workspaceAs("owner"), [{ ...trip, is_manager: false }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByText("Jeep and hotel")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Group options" }));
    expect(screen.getByRole("button", { name: "Report" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Group settings" })).toBeNull();
  });

  it("renames with only the changed field", async () => {
    serve(workspaceAs("member"), [trip], (path, options) =>
      options.method === "PATCH" ? trip : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/settings" });
    const name = await screen.findByLabelText("Name");
    await waitFor(() => expect(name.props.value).toBe("Hunza trip"));
    await fireEvent.changeText(name, "Skardu trip");
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(posted("PATCH")?.[1]?.body).toEqual({ name: "Skardu trip" }));
    expect(posted("PATCH")?.[0]).toBe("/workspaces/w1/groups/g1");
  });

  it("goes back without a request when nothing changed", async () => {
    serve(workspaceAs("member"), [trip]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Group options" }));
    await fireEvent.press(screen.getByRole("button", { name: "Group settings" }));
    const name = await screen.findByLabelText("Name");
    await waitFor(() => expect(name.props.value).toBe("Hunza trip"));
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1"));
    expect(posted("PATCH")).toBeUndefined();
  });

  it("clears the description with null", async () => {
    serve(workspaceAs("member"), [trip], (path, options) =>
      options.method === "PATCH" ? { ...trip, description: null } : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/settings" });
    const description = await screen.findByLabelText("Description (optional)");
    await waitFor(() => expect(description.props.value).toBe("Jeep and hotel"));
    await fireEvent.changeText(description, "");
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(posted("PATCH")?.[1]?.body).toEqual({ description: null }));
  });

  it("archives after confirming and returns to the workspace", async () => {
    serve(workspaceAs("member"), [trip], (path, options) =>
      path === "/workspaces/w1/groups/g1/archive" && options.method === "POST"
        ? { ...trip, status: "archived" }
        : undefined,
    );
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/settings" });
    await fireEvent.press(await screen.findByRole("button", { name: "Archive group" }));
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      await buttons.find((b) => b.style === "destructive")?.onPress?.();
    });
    expect(posted("POST")?.[0]).toBe("/workspaces/w1/groups/g1/archive");
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1"));
  });

  it("explains that open balances block archiving", async () => {
    serve(workspaceAs("member"), [trip], (path, options) => {
      if (options.method === "POST") throw new ApiError(409, "open_balances", "detail");
      return undefined;
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/settings" });
    await fireEvent.press(await screen.findByRole("button", { name: "Archive group" }));
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      await buttons.find((b) => b.style === "destructive")?.onPress?.();
    });
    expect(
      await screen.findByText("Open balances have to be settled or written off first."),
    ).toBeTruthy();
    expect(screen).toHavePathname("/workspaces/w1/groups/g1/settings");
  });

  it("says an archived group is read only", async () => {
    serve(workspaceAs("member"), [{ ...trip, status: "archived" }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/settings" });
    expect(await screen.findByText("This group is archived, so it can't be changed.")).toBeTruthy();
  });

  it("says an archived workspace can't be changed", async () => {
    serve(workspaceAs("member", { status: "archived" }), [trip]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/settings" });
    expect(
      await screen.findByText("This workspace is archived, so it can't be changed."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
  });
});

describe("group report button", () => {
  it("is offered to viewers in archived groups and opens the report", async () => {
    serve(
      workspaceAs("viewer", { status: "archived" }),
      [{ ...trip, status: "archived", is_manager: false }],
      // Everything under the group stays loading.
      (path) =>
        /\/(participants|balances|expenses|settlements)$|\/reports\//.test(path)
          ? new Promise(() => {})
          : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Group options" }));
    await fireEvent.press(screen.getByRole("button", { name: "Report" }));
    expect(screen).toHavePathname("/workspaces/w1/groups/g1/report");
  });
});

describe("restoring a group", () => {
  it("restores an archived group from its screen", async () => {
    let status: Group["status"] = "archived";
    serve(workspaceAs("member"), [], (path, options) => {
      if (path === "/workspaces/w1/groups/g1/restore" && options.method === "POST") {
        status = "active";
        return { ...trip, status };
      }
      if (path === "/workspaces/w1/groups/g1" && !options.method) return { ...trip, status };
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByText("Archived: read only")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Restore group" }));
    expect(posted("POST")?.[0]).toBe("/workspaces/w1/groups/g1/restore");
    await waitFor(() => expect(screen.queryByText("Archived: read only")).toBeNull());
    expect(screen.queryByRole("button", { name: "Restore group" })).toBeNull();
  });

  it("isn't offered to someone who doesn't manage the group", async () => {
    serve(workspaceAs("owner"), [{ ...trip, status: "archived", is_manager: false }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByText("Archived: read only")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Restore group" })).toBeNull();
  });

  it("shows why a restore was refused", async () => {
    serve(workspaceAs("member"), [{ ...trip, status: "archived" }], (path, options) => {
      if (options.method === "POST") throw new ApiError(409, "workspace_archived", "detail");
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Restore group" }));
    expect(
      await screen.findByText("This workspace is archived, so it can't be changed."),
    ).toBeTruthy();
  });
});
