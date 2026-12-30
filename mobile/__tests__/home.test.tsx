import { act, fireEvent, renderRouter, screen, waitFor, within } from "expo-router/testing-library";

import { ApiError } from "../src/api/errors";
import type { Home, HomeGroup, PlacedActivity, WaitingPayment } from "../src/api/home";
import type { RequestOptions } from "../src/api/http";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "bilal@example.com",
    display_name: "Bilal Ahmed",
    email_verified_at: "2026-12-18T00:00:00Z",
    onboarding_completed_at: "2026-12-18T00:00:00Z" as string | null,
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

const trip: HomeGroup = {
  workspace_id: "w1",
  workspace_name: "Friends",
  workspace_status: "active",
  role: "member",
  shared_by: null,
  group_id: "g1",
  group_name: "Hunza trip",
  group_status: "active",
  image_id: null,
  currency: "PKR",
  net: "14200.00",
  last_activity_at: "2026-12-25T00:00:00Z",
};
const house: HomeGroup = {
  ...trip,
  workspace_id: "w2",
  workspace_name: "Flat 12",
  group_id: "g2",
  group_name: "House",
  net: "-6750.00",
};
const zara: WaitingPayment = {
  settlement_id: "s1",
  workspace_id: "w3",
  group_id: "g3",
  group_name: "Office lunch",
  payer: { id: "u9", display_name: "Zara Shah" },
  amount: { amount: "500.00", currency: "PKR" },
  created_at: "2026-12-25T00:00:00Z",
};
const full: Home = {
  totals: [
    { currency: "PKR", owed_to_me: "18300.00", i_owe: "6750.00", net: "11550.00" },
    { currency: "USD", owed_to_me: "0.00", i_owe: "20.50", net: "-20.50" },
  ],
  waiting: [zara],
  groups: [trip, house],
};
const empty: Home = {
  totals: [{ currency: "PKR", owed_to_me: "0.00", i_owe: "0.00", net: "0.00" }],
  waiting: [],
  groups: [],
};

const workspace = {
  id: "w1",
  type: "organization",
  name: "Friends",
  base_currency: "PKR",
  status: "active",
  role: "owner",
  logo_id: null,
  unread_count: 2,
  unread_more: false,
  last_active: true,
};
const page = (data: unknown[], next: string | null = null) => ({ data, next_cursor: next });

function serve(home: Home, extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    switch (`${options.method ?? "GET"} ${path}`) {
      case "GET /me/home":
        return home;
      case "GET /me/workspaces":
        return page([workspace]);
      case "GET /me/notifications/unread-count":
        return { count: 3, more: false };
      default:
        throw new ApiError(404, "not_found", null);
    }
  };
}
const open = (initialUrl: string) => renderRouter("./src/app", { initialUrl });
const button = (name: string | RegExp) => screen.getByRole("button", { name });

afterEach(() => {
  mockSession.authorized.mockClear();
  mockState.user.onboarding_completed_at = "2026-12-18T00:00:00Z";
});

describe("home", () => {
  it("says where the person stands, each currency on its own", async () => {
    serve(full);
    await open("/");
    expect(await screen.findByText("Overall, you get back")).toBeOnTheScreen();
    expect(screen.getByLabelText("PKR 11,550")).toBeOnTheScreen();
    expect(screen.getByLabelText("Owed to you PKR 18,300")).toBeOnTheScreen();
    expect(screen.getByLabelText("You owe PKR 6,750")).toBeOnTheScreen();
    expect(screen.getByText("You owe USD 20.50")).toBeOnTheScreen();
    expect(screen.getByText("Salaam, Bilal")).toBeOnTheScreen();
    expect(await screen.findByLabelText("Notifications, 3 unread")).toBeOnTheScreen();
  });

  it("lists the groups with what each leaves them, and opens one", async () => {
    serve(full);
    await open("/");
    expect(
      await screen.findByLabelText("House, Flat 12, you owe PKR 6,750"),
    ).toBeOnTheScreen();
    await fireEvent.press(button("Hunza trip, Friends, you get back PKR 14,200"));
    expect(screen).toHavePathname("/workspaces/w1/groups/g1");
  });

  it("leaves archived groups to the Groups tab", async () => {
    serve({ ...full, groups: [trip, { ...house, group_status: "archived", net: "0.00" }] });
    await open("/");
    expect(await screen.findByText("Hunza trip")).toBeOnTheScreen();
    expect(screen.queryByText("House")).toBeNull();
  });

  it("confirms a waiting payment with one tap, once", async () => {
    let confirmed = 0;
    let answer: (value: unknown) => void = () => {};
    serve(full, (path, options) => {
      if (path === "/workspaces/w3/settlements/s1/confirm" && options.method === "POST") {
        confirmed += 1;
        return new Promise((resolve) => {
          answer = resolve;
        });
      }
      if (path === "/me/home" && confirmed) return { ...full, waiting: [] };
      return undefined;
    });
    await open("/");
    expect(await screen.findByText("Zara Shah paid you PKR 500")).toBeOnTheScreen();
    expect(screen.getByText("for Office lunch. Did you get it?")).toBeOnTheScreen();
    const confirm = button("Confirm PKR 500 from Zara Shah");
    await act(async () => {
      void fireEvent.press(confirm);
      void fireEvent.press(confirm);
      await Promise.resolve();
      answer({});
    });
    expect(await screen.findByText("Payment confirmed")).toBeOnTheScreen();
    await waitFor(() => expect(screen.queryByText("Zara Shah paid you PKR 500")).toBeNull());
    expect(confirmed).toBe(1);
  });

  it("opens the payment, where it can be rejected", async () => {
    serve(full);
    await open("/");
    await fireEvent.press(await screen.findByText("Zara Shah paid you PKR 500"));
    expect(screen).toHavePathname("/workspaces/w3/payments/s1");
  });

  it("says why a payment couldn't be confirmed, and keeps it", async () => {
    serve(full, (path) => {
      if (path.endsWith("/confirm")) {
        throw new ApiError(409, "settlement_exceeds_outstanding", null);
      }
      return undefined;
    });
    await open("/");
    await fireEvent.press(await screen.findByLabelText("Confirm PKR 500 from Zara Shah"));
    expect(await screen.findByText(/^The debt has gone down/)).toBeOnTheScreen();
    expect(screen.getByText("Zara Shah paid you PKR 500")).toBeOnTheScreen();
  });

  it("shows two waiting payments, and the rest when asked", async () => {
    const waiting = ["s1", "s2", "s3", "s4"].map((settlement_id, day) => ({
      ...zara,
      settlement_id,
      created_at: `2026-12-2${day}T00:00:00Z`,
    }));
    serve({ ...full, waiting });
    await open("/");
    expect(await screen.findAllByText("Zara Shah paid you PKR 500")).toHaveLength(2);
    await fireEvent.press(button("Show 2 more payments"));
    expect(screen.getAllByText("Zara Shah paid you PKR 500")).toHaveLength(4);
  });

  it("shows a payment made for several bills once, and confirms all of it", async () => {
    const waiting = [
      zara,
      { ...zara, settlement_id: "s2", amount: { amount: "250.50", currency: "PKR" } },
    ];
    const sent: unknown[] = [];
    serve({ ...full, waiting }, (path, options) => {
      if (path === "/workspaces/w3/settlements/batch/confirm") {
        sent.push(options.body);
        return { data: [] };
      }
      return undefined;
    });
    await open("/");
    expect(await screen.findByText("Zara Shah paid you PKR 750.50")).toBeOnTheScreen();
    expect(screen.getByText("for 2 bills in Office lunch. Did you get it?")).toBeOnTheScreen();
    await fireEvent.press(button("Confirm PKR 750.50 from Zara Shah"));
    expect(await screen.findByText("Payment confirmed")).toBeOnTheScreen();
    expect(sent).toEqual([{ settlement_ids: ["s1", "s2"] }]);
  });

  it("starts someone new with one clear step", async () => {
    serve(empty);
    await open("/");
    expect(await screen.findByText("All settled up")).toBeOnTheScreen();
    expect(screen.getByText(/^No groups yet/)).toBeOnTheScreen();
    await fireEvent.press(button("New group"));
    expect(screen).toHavePathname("/workspaces/w1/groups/new");
  });

  it("asks where a new group goes only when there is a choice", async () => {
    const other = { ...workspace, id: "w5", name: "Family" };
    const viewer = { ...workspace, id: "w6", name: "Audit", role: "viewer" };
    serve(full, (path) => (path === "/me/workspaces" ? page([workspace, other, viewer]) : undefined));
    await open("/new-group");
    expect(await screen.findByText("Family")).toBeOnTheScreen();
    expect(screen.queryByText("Audit")).toBeNull();
    await fireEvent.press(button(/^Family/));
    expect(screen).toHavePathname("/workspaces/w5/groups/new");
  });

  it("says it can't load once, and tries again", async () => {
    let fail = true;
    serve(full, () => {
      if (fail) throw new ApiError(503, "service_unavailable", null);
      return undefined;
    });
    await open("/");
    await fireEvent.press(await screen.findByRole("button", { name: "Try again" }));
    fail = false;
    await fireEvent.press(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Hunza trip")).toBeOnTheScreen();
  });

  it("welcomes someone new until they say they've seen it", async () => {
    mockState.user.onboarding_completed_at = null;
    serve(empty);
    await open("/");
    expect(await screen.findByText("Welcome to QRZA")).toBeOnTheScreen();
  });
});

describe("the bar at the bottom", () => {
  it("goes between the tabs and says which is open", async () => {
    serve(full);
    await open("/");
    await fireEvent.press(await screen.findByRole("tab", { name: "Groups" }));
    expect(screen).toHavePathname("/groups");
    expect(screen.getByRole("tab", { name: "Groups", selected: true })).toBeOnTheScreen();
    await fireEvent.press(screen.getByRole("tab", { name: "You" }));
    expect(screen).toHavePathname("/account");
    await fireEvent.press(screen.getByRole("tab", { name: "Home" }));
    expect(screen).toHavePathname("/");
  });

  it("adds an expense to the group picked, the last used first", async () => {
    const watching = { ...house, group_id: "g7", group_name: "Books", role: "viewer" as const };
    const old = { ...house, group_id: "g8", group_name: "Old", group_status: "archived" as const };
    serve({ ...full, groups: [trip, house, watching, old] });
    await open("/");
    await fireEvent.press(await screen.findByRole("button", { name: "Add expense" }));
    expect(await screen.findByText("Which group is it for?")).toBeOnTheScreen();
    expect(screen.queryByText("Books")).toBeNull();
    expect(screen.queryByText("Old")).toBeNull();
    await fireEvent.press(button("House, Flat 12"));
    expect(screen).toHavePathname("/workspaces/w2/groups/g2/expenses/new");
  });

  it("goes straight to the only group there is", async () => {
    serve({ ...full, groups: [trip] });
    await open("/add");
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/new"));
  });

  it("offers a group first to someone without one", async () => {
    serve(empty);
    await open("/add");
    expect(await screen.findByText(/^Expenses are shared in a group/)).toBeOnTheScreen();
    expect(button("New group")).toBeOnTheScreen();
  });
});

describe("groups", () => {
  it("lists them by workspace, with those shared by someone else apart", async () => {
    const guest: HomeGroup = {
      ...trip,
      workspace_id: "w8",
      role: "external",
      shared_by: "Ayesha",
      group_id: "g8",
      group_name: "Skardu",
      net: "0.00",
    };
    serve({ ...full, groups: [trip, guest] });
    await open("/groups");
    expect(await screen.findByLabelText("Friends, Owner · 2 unread")).toBeOnTheScreen();
    expect(screen.getByText("Shared with you")).toBeOnTheScreen();
    expect(screen.getByLabelText("Skardu, Shared by Ayesha, settled up")).toBeOnTheScreen();
    await fireEvent.press(button("Friends, Owner · 2 unread"));
    expect(screen).toHavePathname("/workspaces/w1");
  });

  it("is where to join with a code and start a workspace", async () => {
    serve(empty);
    await open("/groups");
    await fireEvent.press(await screen.findByRole("button", { name: "Join with a code" }));
    expect(screen).toHavePathname("/join");
  });
});

describe("activity", () => {
  const item = (id: string, over: Partial<PlacedActivity> = {}): PlacedActivity => ({
    id,
    action: "expense.created",
    summary: `Expense ${id} added`,
    entity_type: "expense",
    entity_id: `e-${id}`,
    created_at: "2026-12-20T10:00:00Z",
    actor: { id: "u2", display_name: "Usman" },
    workspace_id: "w1",
    group_id: "g1",
    group_name: "Hunza trip",
    ...over,
  });

  it("shows what happened everywhere, older on request, each once", async () => {
    serve(full, (path, options) => {
      if (path !== "/me/activity") return undefined;
      return options.query?.cursor === "next"
        ? page([item("a"), item("b")])
        : page([item("a")], "next");
    });
    await open("/activity");
    expect(await screen.findByText("Expense a added")).toBeOnTheScreen();
    expect(screen.getByText(/^Usman · Hunza trip · /)).toBeOnTheScreen();
    await fireEvent.press(button("Show older"));
    expect(await screen.findByText("Expense b added")).toBeOnTheScreen();
    expect(screen.getAllByText("Expense a added")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
  });

  it.each([
    [{}, "/workspaces/w1/expenses/e-a"],
    [{ entity_type: "settlement", entity_id: "s4" }, "/workspaces/w1/payments/s4"],
    [{ entity_type: "group", entity_id: "g1" }, "/workspaces/w1/groups/g1"],
  ])("opens what a line is about %#", async (over, path) => {
    serve(full, (at) => (at === "/me/activity" ? page([item("a", over)]) : undefined));
    await open("/activity");
    await fireEvent.press(await screen.findByText("Expense a added"));
    await waitFor(() => expect(screen).toHavePathname(path));
  });

  it("says when there is nothing yet", async () => {
    serve(empty, (path) => (path === "/me/activity" ? page([]) : undefined));
    await open("/activity");
    expect(await screen.findByText("Nothing has happened in your groups yet.")).toBeOnTheScreen();
    expect(within(screen.root!).queryByText("Show older")).toBeNull();
  });
});
