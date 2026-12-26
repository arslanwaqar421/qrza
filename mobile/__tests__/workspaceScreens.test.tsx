import { router } from "expo-router";
import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { Dashboard } from "../src/api/dashboard";
import type { Workspace } from "../src/api/workspaces";
import { emptyHome } from "./emptyHome";

type Handler = (path: string, options: RequestOptions) => unknown;

// A signed-in session whose API answers come from `mockApi.handler`.
const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: null,
    last_active_workspace_id: null as string | null,
    onboarding_completed_at: "2026-12-18T00:00:00Z" as string | null | undefined,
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

const flat: Workspace = {
  id: "w1",
  type: "organization",
  name: "Flat 4B",
  description: "Rent and bills",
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

const quiet: Dashboard = {
  currency: "PKR",
  outstanding: { owed_to_me: "0.00", i_owe: "0.00", net: "0.00" },
  pending_to_confirm: 0,
  pending_awaiting: 0,
  recent_activity: [],
};

function serve(workspaces: Workspace[], extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces" && !options.method) return { data: workspaces, next_cursor: null };
    if (path === "/me/workspaces" && !options.method) {
      return {
        data: workspaces.map((w) => ({
          id: w.id,
          type: w.type,
          name: w.name,
          base_currency: w.base_currency,
          status: w.status,
          role: w.role,
          unread_count: 0,
          unread_more: false,
          last_active: false,
        })),
        next_cursor: null,
      };
    }
    if (path === "/me/home") return emptyHome;
    if (path === "/me/shared-groups") return { data: [], next_cursor: null };
    if (path === "/me/active-workspace" && options.method === "PUT") return null;
    const match = /^\/workspaces\/([^/]+)$/.exec(path);
    if (match && !options.method) {
      const found = workspaces.find((w) => w.id === match[1]);
      if (!found) throw new ApiError(404, "not_found", null);
      return found;
    }
    if (/^\/workspaces\/[^/]+\/dashboard$/.test(path) && !options.method) return quiet;
    if (/^\/workspaces\/[^/]+\/groups$/.test(path) && !options.method) {
      return { data: [], next_cursor: null };
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("workspaces in the Groups tab", () => {
  it("lists workspaces with the person's role", async () => {
    serve([flat, { ...flat, id: "w2", name: "Family", role: "viewer", status: "archived" }]);
    await renderRouter("src/app", { initialUrl: "/groups" });
    expect(await screen.findByText("Flat 4B")).toBeTruthy();
    expect(screen.getByText("Family")).toBeTruthy();
    expect(screen.getByText("Owner")).toBeTruthy();
    expect(screen.getByText("Viewer · Archived")).toBeTruthy();
  });

  it("explains what to do when there are none", async () => {
    serve([]);
    await renderRouter("src/app", { initialUrl: "/groups" });
    expect(await screen.findByText(/No workspaces yet/)).toBeTruthy();
  });

  it("shows an error with a retry", async () => {
    let fail = true;
    serve([flat], (path) => {
      if (path === "/me/workspaces" && fail) throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/groups" });
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    fail = false;
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Flat 4B")).toBeTruthy();
  });

  it("keeps the list and shows a notice when a refetch fails", async () => {
    let fail = false;
    serve([flat], (path) => {
      if (path === "/me/workspaces" && fail) throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/groups" });
    await fireEvent.press(await screen.findByRole("button", { name: /Flat 4B/ }));
    expect(await screen.findByText("Rent and bills")).toBeTruthy();
    fail = true;
    await act(async () => router.back());
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(screen.getByText("Flat 4B")).toBeTruthy();
    fail = false;
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(screen.queryByText("QRZA is busy right now. Try again shortly.")).toBeNull(),
    );
    expect(screen.getByText("Flat 4B")).toBeTruthy();
  });

  it("opens a workspace", async () => {
    serve([flat]);
    await renderRouter("src/app", { initialUrl: "/groups" });
    await fireEvent.press(await screen.findByRole("button", { name: /Flat 4B/ }));
    expect(screen).toHavePathname("/workspaces/w1");
    expect(await screen.findByText("Rent and bills")).toBeTruthy();
  });
});

describe("new workspace", () => {
  it("creates a PKR workspace by default and opens it", async () => {
    const created = { ...flat, id: "w9", name: "Trip to Hunza", description: null };
    serve([flat, created], (path, options) =>
      path === "/workspaces" && options.method === "POST" ? created : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/new" });
    await fireEvent.changeText(screen.getByLabelText("Name"), "  Trip to Hunza ");
    await fireEvent.press(screen.getByRole("button", { name: "Create workspace" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w9"));
    const post = mockSession.authorized.mock.calls.find(([, o]) => o?.method === "POST");
    expect(post?.[1]?.body).toEqual({
      name: "Trip to Hunza",
      description: null,
      base_currency: "PKR",
      settlement_policy: "automatic",
    });
  });

  it("sends one request when Create is pressed twice", async () => {
    let finish: (value: Workspace) => void = () => {};
    serve([flat], (path, options) =>
      path === "/workspaces" && options.method === "POST"
        ? new Promise<Workspace>((resolve) => {
            finish = resolve;
          })
        : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/new" });
    await fireEvent.changeText(screen.getByLabelText("Name"), "Office lunch");
    const create = screen.getByRole("button", { name: "Create workspace" });
    // Both presses land before the screen re-renders or the request answers.
    await act(async () => {
      void fireEvent.press(create);
      void fireEvent.press(create);
      await Promise.resolve();
      finish(flat);
    });
    const posts = mockSession.authorized.mock.calls.filter(([, o]) => o?.method === "POST");
    expect(posts).toHaveLength(1);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1"));
  });

  it("checks the name before sending", async () => {
    serve([]);
    await renderRouter("src/app", { initialUrl: "/workspaces/new" });
    await fireEvent.press(screen.getByRole("button", { name: "Create workspace" }));
    expect(await screen.findByText("Enter a name.")).toBeTruthy();
    expect(mockSession.authorized).not.toHaveBeenCalledWith("/workspaces", expect.anything());
  });

  it("sends the chosen currency and payment rule", async () => {
    serve([flat], (path, options) =>
      path === "/workspaces" && options.method === "POST" ? flat : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/new" });
    await fireEvent.changeText(screen.getByLabelText("Name"), "Office lunch");
    await fireEvent.press(screen.getByRole("radio", { name: "USD" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Recipient confirms" }));
    await fireEvent.press(screen.getByRole("button", { name: "Create workspace" }));
    await waitFor(() => {
      const post = mockSession.authorized.mock.calls.find(([, o]) => o?.method === "POST");
      expect(post?.[1]?.body).toMatchObject({
        base_currency: "USD",
        settlement_policy: "recipient_confirmation",
      });
    });
  });
});

describe("workspace settings", () => {
  it("is offered to Owners and Admins only", async () => {
    serve([{ ...flat, role: "member" }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    expect(await screen.findByText("Rent and bills")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Workspace settings" })).toBeNull();
  });

  it("saves only what changed", async () => {
    serve([flat], (path, options) =>
      path === "/workspaces/w1" && options.method === "PATCH" ? flat : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    const name = await screen.findByLabelText("Name");
    await waitFor(() => expect(name.props.value).toBe("Flat 4B"));
    await fireEvent.changeText(name, "Flat 5C");
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1", {
        method: "PATCH",
        body: { name: "Flat 5C" },
      }),
    );
  });

  it("clears the description with null", async () => {
    serve([flat], (path, options) =>
      path === "/workspaces/w1" && options.method === "PATCH" ? flat : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    const description = await screen.findByLabelText("Description (optional)");
    await waitFor(() => expect(description.props.value).toBe("Rent and bills"));
    await fireEvent.changeText(description, "");
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1", {
        method: "PATCH",
        body: { description: null },
      }),
    );
  });

  it("saves the currency and payment rule through the settings endpoint", async () => {
    serve([flat], (path, options) =>
      path === "/workspaces/w1/settings" && options.method === "PATCH" ? flat : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    await fireEvent.press(await screen.findByRole("radio", { name: "USD" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Recipient confirms" }));
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/settings", {
        method: "PATCH",
        body: { base_currency: "USD", settlement_policy: "recipient_confirmation" },
      }),
    );
    expect(
      mockSession.authorized.mock.calls.some(
        ([path, options]) => path === "/workspaces/w1" && options?.method === "PATCH",
      ),
    ).toBe(false);
  });

  it("sends the name and the payment rule each to its own endpoint", async () => {
    serve([flat], (path, options) =>
      options.method === "PATCH" && (path === "/workspaces/w1" || path === "/workspaces/w1/settings")
        ? flat
        : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    const name = await screen.findByLabelText("Name");
    await waitFor(() => expect(name.props.value).toBe("Flat 4B"));
    await fireEvent.changeText(name, "Flat 5C");
    await fireEvent.press(screen.getByRole("radio", { name: "Recipient confirms" }));
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    const patches = () => mockSession.authorized.mock.calls.filter(([, o]) => o?.method === "PATCH");
    await waitFor(() => expect(patches()).toHaveLength(2));
    expect(patches()).toEqual([
      ["/workspaces/w1", { method: "PATCH", body: { name: "Flat 5C" } }],
      ["/workspaces/w1/settings", { method: "PATCH", body: { settlement_policy: "recipient_confirmation" } }],
    ]);
  });

  it("stops sending the currency once it gets locked mid-edit", async () => {
    let locked = false;
    serve([flat], (path, options) => {
      if (path === "/workspaces/w1" && !options.method) {
        return locked ? { ...flat, name: "Flat 5C", currency_locked: true } : flat;
      }
      if (path === "/workspaces/w1" && options.method === "PATCH") return { ...flat, name: "Flat 5C" };
      if (path === "/workspaces/w1/settings" && options.method === "PATCH") {
        const body = options.body as Record<string, unknown>;
        if ("base_currency" in body) {
          locked = true;
          throw new ApiError(409, "currency_locked", "detail");
        }
        return { ...flat, name: "Flat 5C", currency_locked: true, settlement_policy: "recipient_confirmation" };
      }
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    const name = await screen.findByLabelText("Name");
    await waitFor(() => expect(name.props.value).toBe("Flat 4B"));
    await fireEvent.changeText(name, "Flat 5C");
    await fireEvent.press(screen.getByRole("radio", { name: "USD" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Recipient confirms" }));
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText("The currency can't change once the workspace has expenses."),
    ).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByRole("radio", { name: "PKR" }).props.accessibilityState).toMatchObject({
        checked: true,
        disabled: true,
      }),
    );
    mockSession.authorized.mockClear();
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/settings", {
        method: "PATCH",
        body: { settlement_policy: "recipient_confirmation" },
      }),
    );
    const patches = mockSession.authorized.mock.calls.filter(([, o]) => o?.method === "PATCH");
    expect(patches).toHaveLength(1);
  });

  it("does not let a locked currency change", async () => {
    serve([{ ...flat, currency_locked: true }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    const usd = await screen.findByRole("radio", { name: "USD" });
    expect(usd.props.accessibilityState).toMatchObject({ disabled: true });
    expect(screen.getByText("The currency is locked: the workspace already has an expense.")).toBeTruthy();
  });

  it("explains a locked currency in plain words", async () => {
    serve([flat], (path, options) => {
      if (options.method === "PATCH") throw new ApiError(409, "currency_locked", "detail");
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    const usd = await screen.findByRole("radio", { name: "USD" });
    await fireEvent.press(usd);
    await fireEvent.press(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText("The currency can't change once the workspace has expenses."),
    ).toBeTruthy();
  });

  it("archives after confirming, then goes home", async () => {
    let archived = false;
    serve([flat], (path, options) => {
      if (path === "/workspaces/w1/archive" && options.method === "POST") {
        archived = true;
        return { ...flat, status: "archived" };
      }
      return undefined;
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    await fireEvent.press(await screen.findByRole("button", { name: "Archive workspace" }));
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      await buttons.find((b) => b.style === "destructive")?.onPress?.();
    });
    expect(archived).toBe(true);
    await waitFor(() => expect(screen).toHavePathname("/"));
  });

  it.each([
    ["personal_workspace", "Your personal workspace can't be archived or shared."],
    ["workspace_archived", "This workspace is archived, so it can't be changed."],
  ])("explains a refused archive (%s) and stays put", async (code, message) => {
    serve([flat], (path, options) => {
      if (path === "/workspaces/w1/archive" && options.method === "POST") {
        throw new ApiError(409, code, "detail");
      }
      return undefined;
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    await fireEvent.press(await screen.findByRole("button", { name: "Archive workspace" }));
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      await buttons.find((b) => b.style === "destructive")?.onPress?.();
    });
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen).toHavePathname("/workspaces/w1/settings");
  });

  it("does not offer archiving to Admins", async () => {
    serve([{ ...flat, role: "admin" }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    expect(await screen.findByRole("button", { name: "Save changes" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Archive workspace" })).toBeNull();
  });

  it("does not offer archiving a personal workspace, even to its Owner", async () => {
    serve([flat, { ...flat, id: "w2", type: "personal", role: "owner" }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w2/settings" });
    expect(await screen.findByRole("button", { name: "Save changes" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Archive workspace" })).toBeNull();
  });

  it("says an archived workspace can't be changed", async () => {
    serve([{ ...flat, status: "archived" }]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
    expect(
      await screen.findByText("This workspace is archived, so it can't be changed."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
  });
});

describe("workspace reports", () => {
  it("is offered to every role, also when archived, and opens the screen", async () => {
    serve([{ ...flat, role: "viewer", status: "archived" }], (path) =>
      path === "/workspaces/w1/reports/personal" ? new Promise(() => {}) : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Reports" }));
    expect(screen).toHavePathname("/workspaces/w1/reports");
  });
});

describe("workspace home dashboard", () => {
  it("shows what you're owed and owe, payments waiting, and recent activity", async () => {
    serve([flat], (path, options) =>
      path === "/workspaces/w1/dashboard" && !options.method
        ? {
            ...quiet,
            outstanding: { owed_to_me: "1500", i_owe: "250.5", net: "1249.5" },
            pending_to_confirm: 2,
            pending_awaiting: 1,
            recent_activity: [
              {
                id: "a1",
                actor: { id: "u2", display_name: "Sana" },
                action: "expense.created",
                entity_type: "expense",
                entity_id: null,
                summary: "Added Groceries",
                created_at: "2026-12-20T10:00:00Z",
              },
              {
                id: "a2",
                actor: { id: "u1", display_name: "Ayesha" },
                action: "settlement.created",
                entity_type: "settlement",
                entity_id: null,
                summary: "Recorded a payment",
                created_at: "2026-12-19T10:00:00Z",
              },
            ],
          }
        : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    expect(await screen.findByLabelText("PKR 1,249.50")).toBeTruthy();
    expect(screen.getByLabelText("Owed to you PKR 1,500")).toBeTruthy();
    expect(screen.getByLabelText("You owe PKR 250.50")).toBeTruthy();
    expect(screen.getByText("2 payments wait for you to confirm. Open Settle up to answer.")).toBeTruthy();
    expect(screen.getByText("1 of your payments waits for the recipient to confirm.")).toBeTruthy();
    expect(screen.getByText("Added Groceries")).toBeTruthy();
    expect(screen.getByText(/^Sana · /)).toBeTruthy();
    expect(screen.getByText(/^You · /)).toBeTruthy();
  });

  it("says all square and that nothing has happened yet", async () => {
    serve([flat]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    expect(await screen.findByText("All settled up")).toBeTruthy();
    expect(screen.getByText("Nothing has happened in your groups yet.")).toBeTruthy();
    expect(screen.queryByText(/for you to confirm/)).toBeNull();
  });

  it("keeps the workspace usable when the dashboard fails", async () => {
    serve([flat], (path) => {
      if (path === "/workspaces/w1/dashboard") throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByText("Rent and bills")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Members" })).toBeTruthy();
  });

  describe("restoring", () => {
    const archived: Workspace = { ...flat, status: "archived", archived_at: "2026-12-20T00:00:00Z" };

    it("restores after confirming and enables editing", async () => {
      serve([archived], (path, options) => {
        if (path === "/workspaces/w1/restore" && options.method === "POST") return flat;
        return undefined;
      });
      const alert = jest.spyOn(Alert, "alert");
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
      await fireEvent.press(await screen.findByRole("button", { name: "Restore workspace" }));
      expect(alert.mock.calls[0][0]).toBe("Restore Flat 4B?");
      expect(alert.mock.calls[0][1]).toBe("Members can make changes again.");
      const buttons = alert.mock.calls[0][2] as AlertButton[];
      await act(async () => {
        await buttons.find((b) => b.text === "Restore")?.onPress?.();
      });
      expect(await screen.findByRole("button", { name: "Save changes" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Restore workspace" })).toBeNull();
    });

    it("sends nothing when cancelled", async () => {
      serve([archived]);
      const alert = jest.spyOn(Alert, "alert");
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
      await fireEvent.press(await screen.findByRole("button", { name: "Restore workspace" }));
      const buttons = alert.mock.calls[0][2] as AlertButton[];
      expect(buttons.find((b) => b.style === "cancel")?.onPress).toBeUndefined();
      expect(mockSession.authorized.mock.calls.some(([, o]) => o?.method === "POST")).toBe(false);
    });

    it("shows the error and clears busy", async () => {
      serve([archived], (path, options) => {
        if (path === "/workspaces/w1/restore" && options.method === "POST") {
          throw new ApiError(403, "forbidden", "detail");
        }
        return undefined;
      });
      const alert = jest.spyOn(Alert, "alert");
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
      await fireEvent.press(await screen.findByRole("button", { name: "Restore workspace" }));
      const buttons = alert.mock.calls[0][2] as AlertButton[];
      await act(async () => {
        await buttons.find((b) => b.text === "Restore")?.onPress?.();
      });
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Restore workspace" }).props.accessibilityState)
          .not.toMatchObject({ disabled: true }),
      );
      expect(screen.getByRole("button", { name: "Restore workspace" })).toBeTruthy();
    });

    it.each([
      ["an Admin", { ...archived, role: "admin" as const }, /archived, so it can't/],
      ["a viewer", { ...archived, role: "viewer" as const }, /archived, so it can't/],
      ["an active workspace", flat, /Rent and bills|Name/],
    ])("does not offer it to %s", async (_n, w, loaded) => {
      serve([w]);
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/settings" });
      expect(await screen.findByText(loaded)).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Restore workspace" })).toBeNull();
    });
  });
});
