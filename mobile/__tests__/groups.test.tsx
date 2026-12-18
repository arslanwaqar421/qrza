import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import {
  canCreateGroup,
  canManageGroup,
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
  restore: jest.fn(async () => {}),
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

function serve(workspace: Workspace, groups: Group[], extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (!options.method) {
      if (path === "/workspaces/w1") return workspace;
      if (path === "/workspaces/w1/groups") return { items: groups, next_offset: null };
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
      const offset = Number(options.query?.offset ?? 0);
      return offset === 0
        ? { items: [trip], next_offset: 200 }
        : { items: [{ ...trip, id: "g2" }], next_offset: null };
    };
    const found = await listGroups("w/1");
    expect(found.map((g) => g.id)).toEqual(["g1", "g2"]);
    expect(calls).toBe(2);
    expect(mockSession.authorized.mock.calls[0][0]).toBe("/workspaces/w%2F1/groups");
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
    expect(await screen.findByText("There are open balances to settle first.")).toBeTruthy();
    expect(screen).toHavePathname("/workspaces/w1/groups/g1/settings");
  });

  it("says an archived group is read only", async () => {
    serve(workspaceAs("member"), [{ ...trip, status: "archived" }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/settings" });
    expect(await screen.findByText("This group is archived, so it can't be changed.")).toBeTruthy();
  });
});
