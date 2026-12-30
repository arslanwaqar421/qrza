import { router } from "expo-router";
import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { Expense, ExpenseSummary, Revision } from "../src/api/expenses";
import type { Group } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { Role, Workspace } from "../src/api/workspaces";
import { formatDay, localToday } from "../src/data/dates";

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
  is_manager: false,
};

const person = (user_id: string, display_name: string) => ({
  user_id,
  display_name,
  role: "member" as const,
  status: "active" as const,
  joined_at: "2026-12-18T00:00:00Z",
});

function summary(id: string, extra: Partial<ExpenseSummary> = {}): ExpenseSummary {
  return {
    id,
    group_id: "g1",
    status: "active",
    title: `Expense ${id}`,
    amount: { amount: "1500.00", currency: "PKR" },
    category: { id: "c1", name: "Food" },
    expense_date: "2026-12-17",
    split_method: "equal",
    revision_no: 1,
    version: 1,
    created_by: { id: "u1", display_name: "Ayesha" },
    my_share: "500.00",
    my_net: "1000.00",
    created_at: "2026-12-17T10:00:00Z",
    updated_at: "2026-12-17T10:00:00Z",
    ...extra,
  };
}

function detail(extra: Partial<Expense> = {}): Expense {
  return {
    ...summary("e1", { title: "Dinner at Cafe Hunza" }),
    description: "Apricot cake too",
    payers: [{ user_id: "u1", amount: "1500.00" }],
    splits: [
      { user_id: "u1", share: "500.00" },
      { user_id: "u3", share: "500.00" },
      { user_id: "u9", share: "500.00" },
    ],
    debts: [
      {
        id: "d1",
        debtor_id: "u3",
        creditor_id: "u1",
        original: "500.00",
        outstanding: "500.00",
        status: "open",
      },
      {
        id: "d2",
        debtor_id: "u9",
        creditor_id: "u1",
        original: "500.00",
        outstanding: "0.00",
        status: "settled",
      },
    ],
    has_completed_settlements: false,
    attachments: [],
    ...extra,
  };
}

const mockPick = jest.fn();
jest.mock("../src/data/pickImage", () => ({
  pickImage: (source: string) => mockPick(source),
}));
jest.mock("expo/fetch", () => ({
  fetch: async () => ({ ok: true, status: 204 }),
}));
jest.mock("expo-file-system", () => ({ File: class {} }));

const receipt = (file_id: string, attached_by: string, attached_at: string) => ({
  file_id,
  content_type: "image/jpeg",
  size_bytes: 2 * 1024 * 1024,
  attached_by,
  attached_at,
});

const revisions: Revision[] = [
  {
    revision_no: 1,
    kind: "original",
    title: "Dinner at Cafe Hunza",
    description: null,
    amount: { amount: "1500.00", currency: "PKR" },
    expense_date: "2026-12-17",
    split_method: "equal",
    reason: null,
    created_by: { id: "u1", display_name: "Ayesha" },
    created_at: "2026-12-17T10:00:00Z",
  },
];

type Setup = {
  role?: Role;
  expense?: Expense;
  /** Pages of the group's expenses, by the cursor that asks for each ("" for the first). */
  pages?: Record<string, { data: ExpenseSummary[]; next_cursor: string | null }>;
  extra?: Handler;
};

function serve({ role = "member", expense = detail(), pages, extra }: Setup = {}) {
  let current = expense;
  let history = revisions;
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces/w1/expenses/e1/reverse" && options.method === "POST") {
      current = { ...current, status: "reversed", revision_no: current.revision_no + 1 };
      history = [
        ...history,
        {
          ...revisions[0],
          revision_no: 2,
          kind: "reversal",
          reason: (options.body as { reason: string }).reason,
        },
      ];
      return current;
    }
    if (!options.method) {
      if (path === "/workspaces/w1") return workspaceAs(role);
      if (path === "/workspaces/w1/groups/g1") return trip;
      if (path === "/workspaces/w1/groups/g1/participants") {
        return {
          data: [person("u1", "Ayesha"), person("u3", "Sana")],
          next_cursor: null,
        };
      }
      if (path === "/workspaces/w1/groups/g1/balances") return { currency: "PKR", items: [] };
      if (path === "/workspaces/w1/groups/g1/expenses") {
        const cursor = String(options.query?.cursor ?? "");
        return pages?.[cursor] ?? { data: [], next_cursor: null };
      }
      if (path === "/workspaces/w1/expenses/e1") return current;
      if (path === "/workspaces/w1/expenses/e1/history") return { items: history };
      if (path === "/workspaces/w1/expenses/e1/comments") return { data: [], next_cursor: null };
      if (path === "/workspaces/w1/settlements") return { data: [], next_cursor: null };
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

const reverseCalls = () =>
  mockSession.authorized.mock.calls.filter((call) => call[0].endsWith("/reverse"));

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("a group's expenses", () => {
  it("opens the recurring expenses, for a Viewer too", async () => {
    serve({
      role: "viewer",
      extra: (path) =>
        path === "/workspaces/w1/groups/g1/recurring-expenses"
          ? { data: [], next_cursor: null }
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Group options" }));
    await fireEvent.press(screen.getByRole("button", { name: "Recurring expenses" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/recurring"));
  });

  it("lists expenses with where each leaves me", async () => {
    serve({
      pages: {
        "": {
          data: [
            summary("e1", { title: "Dinner" }),
            summary("e2", { title: "Jeep", my_net: "-500.00" }),
            summary("e3", { title: "Hotel", my_share: "0.00", my_net: "0.00" }),
            summary("e4", { title: "Fuel", status: "reversed" }),
          ],
          next_cursor: null,
        },
      },
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByLabelText("Dinner, PKR 1,500, you lent PKR 1,000")).toBeTruthy();
    expect(screen.getByLabelText("Jeep, PKR 1,500, your share PKR 500")).toBeTruthy();
    expect(screen.getByLabelText("Hotel, PKR 1,500, not involved")).toBeTruthy();
    expect(screen.getByLabelText("Fuel, PKR 1,500, reversed")).toBeTruthy();
    expect(screen.getAllByText("17 Dec 2026")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("says when there are no expenses yet", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByText("No expenses yet. Tap + to add the first one.")).toBeTruthy();
  });

  it("loads more by cursor, without showing an expense twice", async () => {
    serve({
      pages: {
        "": { data: [summary("e1", { title: "Dinner" })], next_cursor: "c1" },
        c1: {
          data: [summary("e1", { title: "Dinner" }), summary("e2", { title: "Jeep" })],
          next_cursor: null,
        },
      },
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Jeep")).toBeTruthy();
    expect(screen.getAllByText("Dinner")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/groups/g1/expenses", {
      query: { limit: 50, cursor: "c1" },
      signal: expect.any(AbortSignal),
    });
  });

  it("keeps pages loaded with Load more when coming back to the group", async () => {
    // A full first page: Dinner and 49 more.
    const firstPage = [
      summary("e1", { title: "Dinner" }),
      ...Array.from({ length: 49 }, (_, i) => summary(`t${i}`, { title: `Tea ${i}` })),
    ];
    serve({
      pages: {
        "": { data: firstPage, next_cursor: "c1" },
        c1: { data: [summary("e2", { title: "Jeep" })], next_cursor: null },
      },
      extra: (path, options) => {
        // One bigger first page, as asked for when coming back.
        if (path.endsWith("/groups/g1/expenses") && Number(options.query?.limit) > 50) {
          return { data: [...firstPage, summary("e2", { title: "Jeep" })], next_cursor: null };
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Jeep")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: /Dinner/ }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e1"));
    mockSession.authorized.mockClear();
    await act(async () => router.back());
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1"));
    const listCalls = () =>
      mockSession.authorized.mock.calls.filter(
        (call) => call[0] === "/workspaces/w1/groups/g1/expenses",
      );
    await waitFor(() => expect(listCalls()).toHaveLength(1));
    // Both pages again, in one request: the 50 rows of the first page and the one after them.
    expect(listCalls()[0][1]).toEqual({ query: { limit: 51 }, signal: expect.anything() });
    expect(await screen.findByText("Jeep")).toBeTruthy();
    expect(screen.getAllByText("Dinner")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("cancels a Load more still running when the group is left", async () => {
    let signal: AbortSignal | undefined;
    serve({
      pages: { "": { data: [summary("e1", { title: "Dinner" })], next_cursor: "c1" } },
      extra: (path, options) => {
        if (path.endsWith("/groups/g1/expenses") && options.query?.cursor === "c1") {
          signal = options.signal;
          return new Promise(() => {});
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    const loadMore = await screen.findByRole("button", { name: "Load more" });
    await act(async () => {
      void fireEvent.press(loadMore);
    });
    await waitFor(() => expect(signal).toBeDefined());
    expect(signal?.aborted).toBe(false);
    await fireEvent.press(screen.getByRole("button", { name: /Dinner/ }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e1"));
    expect(signal?.aborted).toBe(true);
  });

  it("keeps the group shown when expenses fail to load", async () => {
    let fail = true;
    serve({
      pages: { "": { data: [summary("e1", { title: "Dinner" })], next_cursor: null } },
      extra: (path) => {
        if (path.endsWith("/expenses") && fail) {
          throw new ApiError(503, "service_unavailable", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByText("Hunza trip")).toBeTruthy();
    expect(screen.getByText("2 people in Flat 4B")).toBeTruthy();
    fail = false;
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Dinner")).toBeTruthy();
  });

  it("opens an expense when tapped", async () => {
    serve({ pages: { "": { data: [summary("e1", { title: "Dinner" })], next_cursor: null } } });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: /Dinner/ }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e1"));
  });
});

const LIST = "/workspaces/w1/groups/g1/expenses";

/** The queries the group's list was asked with, oldest first. */
const listQueries = () =>
  mockSession.authorized.mock.calls
    .filter((call) => call[0] === LIST && !call[1]?.method)
    .map((call) => call[1]?.query);

/** A list that answers each search with its own rows, and the pickers' lists. */
const searchable: Handler = (path, options) => {
  if (path === "/workspaces/w1/categories") {
    return {
      data: [{ id: "c1", name: "Food", icon: "food", color: "#000000", system: true }],
      next_cursor: null,
    };
  }
  if (path !== LIST || options.method) return undefined;
  const { limit: _limit, cursor, ...filters } = options.query ?? {};
  if (filters.q === "nothing") return { data: [], next_cursor: null };
  if (Object.keys(filters).length === 0) {
    return { data: [summary("e1", { title: "Dinner" })], next_cursor: null };
  }
  return cursor
    ? { data: [summary("e3", { title: "Fuel" })], next_cursor: null }
    : { data: [summary("e2", { title: "Jeep" })], next_cursor: "n1" };
};

async function openGroup(setup: Setup = { extra: searchable }) {
  serve(setup);
  await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
}

async function search(text: string) {
  const field = await screen.findByLabelText("Search expenses");
  await fireEvent.changeText(field, text);
  await fireEvent(field, "submitEditing");
}

const press = async (name: string | RegExp, role: "button" | "radio" = "button") =>
  fireEvent.press(await screen.findByRole(role, { name }));

describe("searching and filtering a group's expenses", () => {
  it("searches on the search key, trimmed, and not before", async () => {
    await openGroup();
    const field = await screen.findByLabelText("Search expenses");
    expect(field.props.maxLength).toBe(120);
    expect(await screen.findByText("Dinner")).toBeTruthy();
    await fireEvent.changeText(field, "  jeep ");
    expect(listQueries()).toHaveLength(1);
    await fireEvent(field, "submitEditing");
    expect(await screen.findByText("Jeep")).toBeTruthy();
    expect(screen.queryByText("Dinner")).toBeNull();
    expect(listQueries().at(-1)).toEqual({ limit: 50, q: "jeep" });
    await search("   ");
    expect(await screen.findByText("Dinner")).toBeTruthy();
    expect(listQueries().at(-1)).toEqual({ limit: 50 });
  });

  it("filters by who paid, category and dates, together with the search", async () => {
    await openGroup();
    await search("jeep");
    await press("Filter");
    await press("Paid by, Anyone");
    await press("Sana", "radio");
    await press("Category, Any");
    await press("Food", "radio");
    const today = localToday();
    await press("From, Any date");
    await press(formatDay(today));
    await press("To, Any date");
    await press(formatDay(today));
    // Nothing is asked for until the sheet is confirmed.
    expect(listQueries().at(-1)).toEqual({ limit: 50, q: "jeep" });
    await press("Show expenses");
    await waitFor(() =>
      expect(listQueries().at(-1)).toEqual({
        limit: 50,
        q: "jeep",
        paid_by: "u3",
        category_id: "c1",
        from: today,
        to: today,
      }),
    );
    expect(screen.getByRole("button", { name: "Filter, 4 on" })).toBeTruthy();
    expect(screen.getByText("Filter (4)")).toBeTruthy();

    await press("Load more");
    expect(await screen.findByText("Fuel")).toBeTruthy();
    expect(listQueries().at(-1)).toMatchObject({ cursor: "n1", q: "jeep", paid_by: "u3" });

    // Coming back reloads the same list, both pages at once.
    await press(/Jeep/);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e2"));
    mockSession.authorized.mockClear();
    await act(async () => router.back());
    await waitFor(() => expect(listQueries()).toHaveLength(1));
    expect(listQueries()[0]).toMatchObject({ q: "jeep", paid_by: "u3", to: today });
    expect(screen.getByLabelText("Search expenses").props.value).toBe("jeep");

    await press("Clear search and filters");
    expect(await screen.findByText("Dinner")).toBeTruthy();
    expect(listQueries().at(-1)).toEqual({ limit: 50 });
    expect(screen.getByRole("button", { name: "Filter" })).toBeTruthy();
    expect(screen.getByLabelText("Search expenses").props.value).toBe("");
  });

  it("asks for the pages already loaded when coming back to a search", async () => {
    const page = Array.from({ length: 50 }, (_, i) => summary(`t${i}`, { title: `Tea ${i}` }));
    await openGroup({
      extra: (path, options) => {
        if (path !== LIST) return undefined;
        return options.query?.cursor
          ? { data: [summary("e9", { title: "Last" })], next_cursor: null }
          : { data: page, next_cursor: "n1" };
      },
    });
    await search("tea");
    await press("Load more");
    expect(await screen.findByText("Last")).toBeTruthy();
    await press(/Tea 0,/);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/t0"));
    mockSession.authorized.mockClear();
    await act(async () => router.back());
    await waitFor(() => expect(listQueries()).toEqual([{ limit: 51, q: "tea" }]));
  });

  it("cancels a Load more and drops the old rows when the search changes", async () => {
    let signal: AbortSignal | undefined;
    await openGroup({
      extra: (path, options) => {
        if (path !== LIST) return undefined;
        if (options.query?.cursor) {
          signal = options.signal;
          return new Promise(() => {});
        }
        if (options.query?.q) return new Promise(() => {});
        return { data: [summary("e1", { title: "Dinner" })], next_cursor: "n1" };
      },
    });
    const loadMore = await screen.findByRole("button", { name: "Load more" });
    await act(async () => {
      void fireEvent.press(loadMore);
    });
    await waitFor(() => expect(signal).toBeDefined());
    await search("jeep");
    expect(signal?.aborted).toBe(true);
    expect(screen.queryByText("Dinner")).toBeNull();
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(screen.getByLabelText("Search expenses")).toBeTruthy();
    expect(screen.getByLabelText("Loading")).toBeTruthy();
  });

  it("won't confirm a start date after the end date, and says why", async () => {
    await openGroup();
    await press("Filter");
    await press("From, Any date");
    await press(formatDay(localToday()));
    await press("To, Any date");
    await press("Previous month");
    const before = new Date();
    before.setDate(0);
    await press(formatDay(localToday(before)));
    expect(screen.getByText("The start date is after the end date.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Show expenses" })).toBeDisabled();
    await press(/^To, /);
    await press("Any date");
    expect(screen.queryByText("The start date is after the end date.")).toBeNull();
    expect(screen.getByRole("button", { name: "Show expenses" })).toBeEnabled();
  });

  it("says when nothing matches, and keeps the search shown", async () => {
    await openGroup();
    await search("nothing");
    expect(await screen.findByText("No expenses match.")).toBeTruthy();
    expect(screen.getByLabelText("Search expenses")).toBeTruthy();
  });

  it("hides the search when the group has no expenses", async () => {
    await openGroup({});
    expect(await screen.findByText("No expenses yet. Tap + to add the first one.")).toBeTruthy();
    expect(screen.queryByLabelText("Search expenses")).toBeNull();
    expect(screen.queryByRole("button", { name: "Filter" })).toBeNull();
  });

  it("keeps the other filters working when a picker's list fails", async () => {
    await openGroup({
      role: "viewer",
      extra: (path, options) => {
        if (path === "/workspaces/w1/categories") {
          throw new ApiError(503, "service_unavailable", "server words");
        }
        return searchable(path, options);
      },
    });
    await press("Filter");
    await press("Category, Any");
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    await press("Done");
    await press("Paid by, Anyone");
    await press("Sana", "radio");
    await press("Show expenses");
    expect(await screen.findByText("Jeep")).toBeTruthy();
    expect(listQueries().at(-1)).toEqual({ limit: 50, paid_by: "u3" });
  });
});

const expenseUrl = "/workspaces/w1/groups/g1/expenses/e1";

describe("an expense", () => {
  it("shows its details with people's names", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByText("Dinner at Cafe Hunza")).toBeTruthy();
    expect(screen.getByText("Apricot cake too")).toBeTruthy();
    expect(screen.getByText("Food")).toBeTruthy();
    expect(screen.getByText("17 Dec 2026")).toBeTruthy();
    expect(screen.getByText("Split equally")).toBeTruthy();
    expect(screen.getByText("Sana owes you")).toBeTruthy();
    // A settled debt isn't open.
    expect(screen.queryByText(/Former participant owes/)).toBeNull();
    expect(screen.getByText("Former participant")).toBeTruthy();
    expect(screen.getAllByText("You").length).toBeGreaterThan(0);
    expect(await screen.findByText("Added")).toBeTruthy();
  });

  it("shows each person's input and names an unknown category", async () => {
    serve({
      expense: detail({
        split_method: "percentage",
        category: { id: "c1", name: null },
        splits: [
          { user_id: "u1", share: "750.00", percent: "50" },
          { user_id: "u3", share: "750.00", percent: "50" },
        ],
        debts: [
          {
            id: "d1",
            debtor_id: "u1",
            creditor_id: "u3",
            original: "750.00",
            outstanding: "250.00",
            status: "partially_settled",
          },
        ],
      }),
    });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByText("Uncategorised")).toBeTruthy();
    expect(screen.getAllByText("50%")).toHaveLength(2);
    expect(screen.getByText("You owe Sana")).toBeTruthy();
    expect(screen.getByText("PKR 250.00")).toBeTruthy();
  });

  it("reverses after a reason and a confirmation, then reloads", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "  Entered twice\r\n ");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    expect(alert).toHaveBeenCalledTimes(1);
    await pressDestructive(alert);
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/expenses/e1/reverse", {
      method: "POST",
      body: { reason: "Entered twice" },
      ifMatch: '"1"',
    });
    expect(
      await screen.findByText("Reversed: no longer counts towards balances"),
    ).toBeTruthy();
    expect(await screen.findByText("Entered twice")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reverse expense" })).toBeNull();
  });

  it("asks for a valid reason before confirming", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText("Enter a reason.")).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "a".repeat(501));
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText("Use at most 500 characters.")).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "tab\there");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText("Remove hidden or control characters.")).toBeTruthy();
    expect(alert).not.toHaveBeenCalled();
    expect(reverseCalls()).toHaveLength(0);
  });

  it("explains a refusal because money was settled, and stops offering it", async () => {
    let settled = false;
    serve({
      extra: (path, options) => {
        if (path.endsWith("/reverse")) {
          settled = true;
          throw new ApiError(409, "settlements_exist", "server words");
        }
        if (path === "/workspaces/w1/expenses/e1" && !options.method && settled) {
          return detail({ has_completed_settlements: true });
        }
        return undefined;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "Wrong group");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    await pressDestructive(alert);
    expect(
      await screen.findByText(
        "Money has already been settled against this expense, so it can't be changed.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    await waitFor(() => expect(screen.queryByLabelText("Why reverse it?")).toBeNull());
  });

  it("reloads when someone else changed it, and says so", async () => {
    let changed = false;
    serve({
      extra: (path, options) => {
        if (path.endsWith("/reverse")) {
          changed = true;
          throw new ApiError(412, "version_conflict", "server words");
        }
        if (path === "/workspaces/w1/expenses/e1" && !options.method && changed) {
          return detail({ title: "Dinner, corrected", revision_no: 2 });
        }
        return undefined;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "Wrong group");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    await pressDestructive(alert);
    expect(
      await screen.findByText(
        "Someone changed this expense. It has been reloaded, so check it and try again.",
      ),
    ).toBeTruthy();
    expect(await screen.findByText("Dinner, corrected")).toBeTruthy();
    // The reason stays, to try again against the new revision.
    expect(screen.getByLabelText("Why reverse it?").props.value).toBe("Wrong group");
  });

  it("sends one reversal when confirmed twice quickly", async () => {
    let release: (value: unknown) => void = () => {};
    serve({
      extra: (path) =>
        path.endsWith("/reverse")
          ? new Promise((resolve) => {
              release = resolve;
            })
          : undefined,
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "Wrong group");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    const destructive = buttons.find((b) => b.style === "destructive");
    await act(async () => {
      destructive?.onPress?.();
      destructive?.onPress?.();
      release(detail({ status: "reversed" }));
    });
    expect(reverseCalls()).toHaveLength(1);
  });

  it("explains a refusal because it was reversed already, and shows it reversed", async () => {
    let gone = false;
    serve({
      extra: (path, options) => {
        if (path.endsWith("/reverse")) {
          gone = true;
          throw new ApiError(409, "expense_reversed", "server words");
        }
        if (path === "/workspaces/w1/expenses/e1" && !options.method && gone) {
          return detail({ status: "reversed", revision_no: 2 });
        }
        return undefined;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "Wrong group");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    await pressDestructive(alert);
    expect(
      await screen.findByText("This expense has been reversed, so it can't be changed."),
    ).toBeTruthy();
    expect(
      await screen.findByText("Reversed: no longer counts towards balances"),
    ).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    await waitFor(() => expect(screen.queryByLabelText("Why reverse it?")).toBeNull());
  });

  it.each([
    [403, "forbidden"],
    [404, "expense_not_found"],
  ] as const)("reloads after a %i refusal", async (status, code) => {
    serve({
      extra: (path) => {
        if (path.endsWith("/reverse")) throw new ApiError(status, code, "server words");
        return undefined;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "Wrong group");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    const reads = () =>
      mockSession.authorized.mock.calls.filter(
        (call) => call[0] === "/workspaces/w1/expenses/e1" && !call[1]?.method,
      ).length;
    const before = reads();
    await pressDestructive(alert);
    await waitFor(() => expect(reads()).toBe(before + 1));
  });

  it("shows the history in the order it came, oldest first", async () => {
    const history: Revision[] = [
      revisions[0],
      { ...revisions[0], revision_no: 2, kind: "correction", reason: "Wrong amount" },
      { ...revisions[0], revision_no: 3, kind: "edit", reason: null },
    ];
    serve({
      extra: (path) => (path.endsWith("/history") ? { items: history } : undefined),
    });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByText("Wrong amount")).toBeTruthy();
    const labels = screen
      .getAllByText(/^(Added|Corrected|Edited)$/)
      .map((node) => node.props.children);
    expect(labels).toEqual(["Added", "Corrected", "Edited"]);
  });

  it("doesn't show an expense of another group", async () => {
    serve({ expense: detail({ group_id: "g2" }) });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(
      await screen.findByText(
        "We couldn't find that expense. It may have been removed, or you no longer have access.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Dinner at Cafe Hunza")).toBeNull();
    expect(screen.queryByRole("button", { name: "Reverse expense" })).toBeNull();
  });

  it("opens one confirmation when Continue is pressed twice, and another after Cancel", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "Wrong group");
    const continueButton = screen.getByRole("button", { name: "Continue" });
    await fireEvent.press(continueButton);
    await fireEvent.press(continueButton);
    expect(alert).toHaveBeenCalledTimes(1);
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      buttons.find((b) => b.style === "cancel")?.onPress?.();
    });
    await fireEvent.press(continueButton);
    expect(alert).toHaveBeenCalledTimes(2);
    expect(reverseCalls()).toHaveLength(0);
  });

  it("shows the reversed expense while it reloads, without offering to reverse it", async () => {
    let reversedAlready = false;
    serve({
      extra: (path, options) => {
        if (path.endsWith("/reverse")) {
          reversedAlready = true;
          return detail({ status: "reversed", revision_no: 2 });
        }
        // The reload after the reversal never answers in this test.
        if (path === "/workspaces/w1/expenses/e1" && !options.method && reversedAlready) {
          return new Promise(() => {});
        }
        return undefined;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reverse expense" }));
    await fireEvent.changeText(screen.getByLabelText("Why reverse it?"), "Wrong group");
    await fireEvent.press(screen.getByRole("button", { name: "Continue" }));
    await pressDestructive(alert);
    expect(
      await screen.findByText("Reversed: no longer counts towards balances"),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reverse expense" })).toBeNull();
    expect(screen.queryByLabelText("Why reverse it?")).toBeNull();
  });

  it("lets an Owner reverse someone else's expense", async () => {
    serve({
      role: "owner",
      expense: detail({ created_by: { id: "u3", display_name: "Sana" } }),
    });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByRole("button", { name: "Reverse expense" })).toBeTruthy();
  });

  it.each([
    ["someone else's, for a Member", "member", detail({ created_by: { id: "u3", display_name: "Sana" } })],
    ["a Viewer", "viewer", detail()],
    ["a reversed expense", "owner", detail({ status: "reversed" })],
    ["a settled expense", "owner", detail({ has_completed_settlements: true })],
  ] as const)("doesn't offer reversing %s", async (_name, role, expense) => {
    serve({ role, expense });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByText("Paid by")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reverse expense" })).toBeNull();
  });

  it("keeps the expense shown when its history fails to load", async () => {
    serve({
      extra: (path) => {
        if (path.endsWith("/history")) throw new ApiError(503, "service_unavailable", null);
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByText("Dinner at Cafe Hunza")).toBeTruthy();
  });
});

describe("an expense's receipts", () => {
  const two = [
    receipt("f2", "u3", "2026-12-19T10:00:00Z"),
    receipt("f1", "u1", "2026-12-18T10:00:00Z"),
  ];
  const attach = "/workspaces/w1/expenses/e1/attachments";

  it("says when there are none", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByText("No receipts yet.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add receipt" })).toBeTruthy();
  });

  it("lists them oldest first, and offers removing only one's own", async () => {
    serve({ expense: detail({ attachments: two }) });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByRole("button", { name: /^Receipt 1, You · .*2\.0 MB$/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Receipt 2, Sana · / })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Remove receipt 1" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Remove receipt 2" })).toBeNull();
  });

  it("doesn't offer adding or removing to a Viewer", async () => {
    serve({ role: "viewer", expense: detail({ attachments: two }) });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    expect(await screen.findByRole("button", { name: /^Receipt 1,/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add receipt" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Remove receipt/ })).toBeNull();
  });

  it("uploads a picked image and lists it", async () => {
    let attached = false;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/uploads") {
          return { file_id: "f1", url: "https://s.example", fields: {}, expires_at: "" };
        }
        if (path.endsWith("/complete")) return {};
        if (path === attach) {
          attached = true;
          return {};
        }
        if (path === "/workspaces/w1/expenses/e1" && !options.method && attached) {
          return detail({ attachments: [two[1]] });
        }
        return undefined;
      },
    });
    mockPick.mockResolvedValue({
      status: "picked",
      image: { uri: "file:///r.jpg", type: "image/jpeg", size: 10 },
    });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Add receipt" }));
    await fireEvent.press(screen.getByRole("button", { name: "Choose from photos" }));
    expect(mockPick).toHaveBeenCalledWith("library");
    expect(await screen.findByRole("button", { name: /^Receipt 1,/ })).toBeTruthy();
    expect(mockSession.authorized).toHaveBeenCalledWith(attach, {
      method: "POST",
      body: { file_id: "f1" },
      signal: expect.any(AbortSignal),
    });
  });

  it("says why an image was refused, and nothing on cancel", async () => {
    serve();
    mockPick.mockResolvedValueOnce({ status: "cancelled" });
    mockPick.mockResolvedValueOnce({ status: "refused", message: "Only JPEG." });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Add receipt" }));
    await fireEvent.press(screen.getByRole("button", { name: "Choose a file" }));
    expect(screen.queryByRole("alert")).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Choose a file" }));
    expect(await screen.findByText("Only JPEG.")).toBeTruthy();
    expect(mockSession.authorized.mock.calls.some((c) => c[0].endsWith("/uploads"))).toBe(false);
  });

  it("asks for a link on each open, with a retry when it fails", async () => {
    let fail = true;
    serve({
      expense: detail({ attachments: [two[1]] }),
      extra: (path) => {
        if (path !== "/workspaces/w1/files/f1/url") return undefined;
        if (fail) throw new ApiError(503, "service_unavailable", null);
        return { url: "https://s.example/r.jpg", expires_at: "" };
      },
    });
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: /^Receipt 1,/ }));
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    fail = false;
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    const image = await screen.findByLabelText("Receipt 1 image");
    expect(image.props.source).toEqual({ uri: "https://s.example/r.jpg" });
    await fireEvent(image, "error");
    expect(screen.getByText("The image couldn't be loaded.")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText("The image couldn't be loaded.")).toBeNull();
  });

  it.each([204, 404])("removes after a confirmation (%i)", async (status) => {
    serve({
      expense: detail({ attachments: [two[1]] }),
      extra: (path, options) => {
        if (options.method !== "DELETE") return undefined;
        if (status === 404) throw new ApiError(404, "attachment_not_found", null);
        return null;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: expenseUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Remove receipt 1" }));
    await pressDestructive(alert);
    expect(await screen.findByText("No receipts yet.")).toBeTruthy();
    expect(mockSession.authorized).toHaveBeenCalledWith(`${attach}/f1`, {
      method: "DELETE",
      signal: expect.any(AbortSignal),
    });
  });
});
