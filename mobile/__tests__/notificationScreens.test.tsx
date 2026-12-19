import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";

import type { RequestOptions } from "../src/api/http";
import type { AppNotification } from "../src/api/notifications";
import type { PushStatus } from "../src/notifications/push";

type Handler = (path: string, options: RequestOptions) => unknown;

const W = "3f2504e0-4f89-41d3-9a0c-0305e82c3301";
const S = "6f9619ff-8b86-4d01-b42d-00cf4fc964ff";
const E = "9b2d3c1a-1111-4d01-b42d-00cf4fc964ff";
const G = "0c6a3b5e-2222-4d01-b42d-00cf4fc964ff";
const N1 = "a1a1a1a1-0000-4000-8000-000000000001";
const N2 = "a1a1a1a1-0000-4000-8000-000000000002";
const N3 = "a1a1a1a1-0000-4000-8000-000000000003";

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: "2026-12-18T00:00:00Z",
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

type Response = {
  actionIdentifier: string;
  notification: { request: { identifier: string; content: { data: unknown } } };
};
const mockPush = {
  configured: false,
  status: "ask" as PushStatus,
  enablePush: jest.fn(async (_options: { ask: boolean }): Promise<PushStatus> => "on"),
  last: null as Response | null,
  listener: null as ((response: Response) => void) | null,
};
jest.mock("../src/notifications/push", () => ({
  pushConfigured: () => mockPush.configured,
  pushStatus: async () => mockPush.status,
  enablePush: (options: { ask: boolean }) => mockPush.enablePush(options),
  startPush: () => () => {},
  takeLaunchResponse: () => mockPush.last,
}));
jest.mock("expo-notifications", () => ({
  DEFAULT_ACTION_IDENTIFIER: "expo.modules.notifications.actions.DEFAULT",
  getLastNotificationResponse: () => mockPush.last,
  clearLastNotificationResponse: () => {
    mockPush.last = null;
  },
  addNotificationResponseReceivedListener: (listener: (response: Response) => void) => {
    mockPush.listener = listener;
    return { remove: () => (mockPush.listener = null) };
  },
}));

function note(id: string, extra: Partial<AppNotification> = {}): AppNotification {
  return {
    id,
    workspace_id: W,
    category: "settlement_pending",
    title: "Payment to confirm",
    body: "Sana says they paid you PKR 300.00.",
    entity_type: "settlement",
    entity_id: S,
    data: {},
    read_at: null,
    created_at: "2026-12-18T10:00:00Z",
    ...extra,
  };
}

const first = [
  note(N1),
  note(N2, {
    title: "Expense added",
    body: "Bilal added Dinner.",
    entity_type: "expense",
    entity_id: E,
    read_at: "2026-12-18T11:00:00Z",
  }),
];

function serve(extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/me/notifications" && !options.method) {
      if (options.query?.offset === 2) {
        // A page that repeats one already shown, as newer notifications shift pages.
        return { items: [first[1], note(N3, { title: "Older one" })], next_offset: null };
      }
      return { items: first, next_offset: 2 };
    }
    if (path === "/me/notifications/unread-count") return { count: 3, more: false };
    if (path.startsWith("/me/notifications/") && options.method === "POST") return undefined;
    if (path === "/workspaces" && !options.method) return { items: [], next_offset: null };
    if (path === `/workspaces/${W}/expenses/${E}`) return { id: E, group_id: G };
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const posts = (path: string) =>
  mockSession.authorized.mock.calls.filter(
    (call) => call[0] === path && (call[1] as RequestOptions | undefined)?.method === "POST",
  );

beforeEach(() => {
  mockPush.configured = false;
  mockPush.status = "ask";
  mockPush.last = null;
  mockPush.listener = null;
});

afterEach(() => {
  mockSession.authorized.mockClear();
  mockPush.enablePush.mockClear();
});

describe("notifications inbox", () => {
  it("shows the unread count on Home and opens the inbox", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/" });
    const link = await screen.findByLabelText("Notifications, 3 unread");
    await fireEvent.press(link);
    await waitFor(() => expect(screen).toHavePathname("/notifications"));
  });

  it("lists notifications as text, marks one read when opened and goes to its payment", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notifications" });
    expect(await screen.findByText("Payment to confirm")).toBeTruthy();
    expect(screen.getAllByText("New")).toHaveLength(1);
    await fireEvent.press(screen.getByLabelText(/^Unread\. Payment to confirm/));
    expect(posts(`/me/notifications/${N1}/read`)).toHaveLength(1);
    await waitFor(() => expect(screen).toHavePathname(`/workspaces/${W}/payments/${S}`));
  });

  it("opens an expense notification at the expense in its group", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notifications" });
    await fireEvent.press(await screen.findByLabelText(/^Expense added/));
    // Already read: nothing to mark.
    expect(posts(`/me/notifications/${N2}/read`)).toHaveLength(0);
    await waitFor(() =>
      expect(screen).toHavePathname(`/workspaces/${W}/groups/${G}/expenses/${E}`),
    );
  });

  it("marks everything read", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notifications" });
    await fireEvent.press(await screen.findByRole("button", { name: "Mark all as read" }));
    expect(posts("/me/notifications/read-all")).toHaveLength(1);
    await waitFor(() => expect(screen.queryByText("New")).toBeNull());
    expect(screen.queryByRole("button", { name: "Mark all as read" })).toBeNull();
  });

  it("shows older notifications once each", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notifications" });
    await fireEvent.press(await screen.findByRole("button", { name: "Show older" }));
    expect(await screen.findByText("Older one")).toBeTruthy();
    expect(screen.getAllByText("Expense added")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
  });

  it("hides the push card when this build has no push", async () => {
    serve();
    mockPush.status = "unavailable";
    await renderRouter("src/app", { initialUrl: "/notifications" });
    expect(await screen.findByText("Payment to confirm")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Turn on notifications" })).toBeNull();
  });

  it("asks for permission only when the person turns push on", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notifications" });
    const button = await screen.findByRole("button", { name: "Turn on notifications" });
    expect(mockPush.enablePush).not.toHaveBeenCalledWith({ ask: true });
    await fireEvent.press(button);
    expect(mockPush.enablePush).toHaveBeenCalledWith({ ask: true });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Turn on notifications" })).toBeNull(),
    );
  });

  it("points to the phone's settings when push was refused", async () => {
    serve();
    mockPush.status = "blocked";
    await renderRouter("src/app", { initialUrl: "/notifications" });
    expect(await screen.findByRole("button", { name: "Open settings" })).toBeTruthy();
  });
});

describe("tapping a push", () => {
  const tap = (data: unknown, id = "push-1"): Response => ({
    actionIdentifier: "expo.modules.notifications.actions.DEFAULT",
    notification: { request: { identifier: id, content: { data } } },
  });

  it("opens the payment from the ids in the push and marks it read", async () => {
    serve();
    mockPush.configured = true;
    await renderRouter("src/app", { initialUrl: "/" });
    await waitFor(() => expect(mockPush.listener).not.toBeNull());
    await act(async () =>
      mockPush.listener?.(
        tap({ notification_id: N1, workspace_id: W, entity_type: "settlement", entity_id: S }),
      ),
    );
    await waitFor(() => expect(screen).toHavePathname(`/workspaces/${W}/payments/${S}`));
    expect(posts(`/me/notifications/${N1}/read`)).toHaveLength(1);
  });

  it("opens the push that launched the app, once", async () => {
    serve();
    mockPush.configured = true;
    mockPush.last = tap({ workspace_id: W, entity_type: "expense", entity_id: E }, "push-2");
    await renderRouter("src/app", { initialUrl: "/" });
    await waitFor(() =>
      expect(screen).toHavePathname(`/workspaces/${W}/groups/${G}/expenses/${E}`),
    );
    expect(mockPush.last).toBeNull();
  });

  it("goes to the inbox for a push without usable ids", async () => {
    serve();
    mockPush.configured = true;
    await renderRouter("src/app", { initialUrl: "/" });
    await waitFor(() => expect(mockPush.listener).not.toBeNull());
    await act(async () => mockPush.listener?.(tap({ workspace_id: "../x" }, "push-3")));
    await waitFor(() => expect(screen).toHavePathname("/notifications"));
  });
});
