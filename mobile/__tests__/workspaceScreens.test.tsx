import { router } from "expo-router";
import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { Workspace } from "../src/api/workspaces";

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
};

function serve(workspaces: Workspace[], extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces" && !options.method) return { items: workspaces, next_offset: null };
    if (path === "/me/workspaces" && !options.method) {
      return {
        items: workspaces.map((w) => ({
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
        next_offset: null,
      };
    }
    if (path === "/me/active-workspace" && options.method === "PUT") return null;
    const match = /^\/workspaces\/([^/]+)$/.exec(path);
    if (match && !options.method) {
      const found = workspaces.find((w) => w.id === match[1]);
      if (!found) throw new ApiError(404, "not_found", null);
      return found;
    }
    if (/^\/workspaces\/[^/]+\/groups$/.test(path) && !options.method) {
      return { items: [], next_offset: null };
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("home", () => {
  it("lists workspaces with the person's role", async () => {
    serve([flat, { ...flat, id: "w2", name: "Family", role: "viewer", status: "archived" }]);
    await renderRouter("src/app", { initialUrl: "/" });
    expect(await screen.findByText("Flat 4B")).toBeTruthy();
    expect(screen.getByText("Family")).toBeTruthy();
    expect(screen.getByText("Viewer")).toBeTruthy();
    expect(screen.getByText("Archived")).toBeTruthy();
  });

  it("explains what to do when there are none", async () => {
    serve([]);
    await renderRouter("src/app", { initialUrl: "/" });
    expect(await screen.findByText(/No workspaces yet/)).toBeTruthy();
  });

  it("shows an error with a retry", async () => {
    let fail = true;
    serve([flat], (path) => {
      if (path === "/me/workspaces" && fail) throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/" });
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
    await renderRouter("src/app", { initialUrl: "/" });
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
    await renderRouter("src/app", { initialUrl: "/" });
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
