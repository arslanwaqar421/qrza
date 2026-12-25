import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";

import { ApiError, NetworkError } from "../src/api/errors";
import type { Expense } from "../src/api/expenses";
import type { Group } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { Role, Workspace } from "../src/api/workspaces";
import { localToday } from "../src/data/expenseForm";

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

const categories = [
  { id: "c1", name: "General", icon: "tag", color: "#888888", system: true },
  { id: "c2", name: "Food", icon: "food", color: "#ff0000", system: true },
];

function expense(extra: Partial<Expense> = {}): Expense {
  return {
    id: "e1",
    group_id: "g1",
    status: "active",
    title: "Dinner at Cafe Hunza",
    amount: { amount: "1500.00", currency: "PKR" },
    category: { id: "c2", name: "Food" },
    expense_date: "2026-11-02",
    split_method: "percentage",
    revision_no: 1,
    version: 1,
    created_by: { id: "u1", display_name: "Ayesha" },
    my_share: "750.00",
    my_net: "750.00",
    created_at: "2026-11-02T10:00:00Z",
    updated_at: "2026-11-02T10:00:00Z",
    description: "Apricot cake too",
    payers: [{ user_id: "u1", amount: "1500.00" }],
    splits: [
      { user_id: "u1", share: "750.00", percent: "50.0000" },
      { user_id: "u3", share: "750.00", percent: "50.0000" },
    ],
    debts: [],
    has_completed_settlements: false,
    attachments: [],
    ...extra,
  };
}

type Setup = { role?: Role; group?: Group; current?: Expense; extra?: Handler };

function serve({ role = "member", group = trip, current = expense(), extra }: Setup = {}) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces/w1/expenses/preview-split" && options.method === "POST") {
      return {
        currency: "PKR",
        shares: [
          { user_id: "u1", share: "750.00" },
          { user_id: "u3", share: "750.00" },
        ],
        debts: [{ debtor_id: "u3", creditor_id: "u1", amount: "750.00" }],
      };
    }
    if (path === "/workspaces/w1/groups/g1/expenses" && options.method === "POST") {
      return expense({ id: "e7", title: (options.body as { title: string }).title });
    }
    if (path === "/workspaces/w1/expenses/e1" && options.method === "PUT") {
      return { ...current, revision_no: current.revision_no + 1 };
    }
    if (!options.method) {
      if (path === "/workspaces/w1") return workspaceAs(role);
      if (path === "/workspaces/w1/groups/g1") return group;
      if (path === "/workspaces/w1/groups/g1/participants") {
        return { data: [person("u1", "Ayesha"), person("u3", "Sana")], next_cursor: null };
      }
      if (path === "/workspaces/w1/categories") return { data: categories, next_cursor: null };
      if (path === "/workspaces/w1/groups/g1/balances") return { currency: "PKR", items: [] };
      if (path === "/workspaces/w1/groups/g1/expenses") return { data: [], next_cursor: null };
      if (path === "/workspaces/w1/expenses/e1") return current;
      if (path === "/workspaces/w1/expenses/e7") return expense({ id: "e7" });
      if (path.endsWith("/history")) return { items: [] };
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const callsTo = (path: string, method: string) =>
  mockSession.authorized.mock.calls.filter(
    (call) => call[0] === path && call[1]?.method === method,
  );

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

const newUrl = "/workspaces/w1/groups/g1/expenses/new";

describe("adding an expense", () => {
  it("checks the split, shows each share, then saves and opens the expense", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "  Jeep to Khunjerab ");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    expect(screen.queryByRole("button", { name: "Save expense" })).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));

    const ledger = {
      amount: { amount: "1500.00", currency: "PKR" },
      payers: [{ user_id: "u1", amount: "1500.00" }],
      split: { method: "equal", participants: [{ user_id: "u1" }, { user_id: "u3" }] },
    };
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/expenses/preview-split", {
      method: "POST",
      body: { group_id: "g1", ...ledger },
      signal: expect.any(AbortSignal),
    });
    expect(await screen.findByText("Each person's share")).toBeTruthy();
    // Each name shows by its box to tick and again by its share.
    expect(screen.getAllByText("You")).toHaveLength(2);
    expect(screen.getAllByText("Sana")).toHaveLength(2);
    expect(screen.getAllByText("PKR 750.00")).toHaveLength(2);

    await fireEvent.press(screen.getByRole("button", { name: "Save expense" }));
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/groups/g1/expenses", {
      method: "POST",
      body: {
        title: "Jeep to Khunjerab",
        description: null,
        category_id: "c1",
        expense_date: localToday(),
        ...ledger,
      },
      idempotencyKey: expect.stringMatching(/^[A-Za-z0-9_-]{16,128}$/),
    });
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e7"));
  });

  async function fillAndCheck() {
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Rent");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    await screen.findByRole("button", { name: "Save expense" });
  }

  const recurringPath = "/workspaces/w1/groups/g1/recurring-expenses";
  const template = {
    title: "Rent",
    description: null,
    category_id: "c1",
    amount: { amount: "1500.00", currency: "PKR" },
    payers: [{ user_id: "u1", amount: "1500.00" }],
    split: { method: "equal", participants: [{ user_id: "u1" }, { user_id: "u3" }] },
  };

  it.each([
    ["Once on a later date", "Date to add it", { rule: "once", interval: 1, end_date: null }],
    ["Monthly", "First date", { rule: "monthly", interval: 2, end_date: "2100-12-31" }],
  ])("saves %s as a schedule and opens the list", async (choice, label, schedule) => {
    serve({
      extra: (path, options) =>
        path === recurringPath
          ? options.method
            ? { id: "r1" }
            : { data: [], next_cursor: null }
          : undefined,
    });
    await fillAndCheck();
    await fireEvent.press(screen.getByRole("radio", { name: choice }));
    expect(screen.queryByRole("radio", { name: "Yesterday" })).toBeNull();
    // Choosing when doesn't undo the checked split.
    expect(screen.getByRole("button", { name: "Save expense" })).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText(label), localToday());
    if (schedule.rule === "once") {
      expect(screen.queryByLabelText("Ends on (optional)")).toBeNull();
    } else {
      await fireEvent.changeText(screen.getByLabelText("Every (months)"), "2");
      await fireEvent.changeText(screen.getByLabelText("Ends on (optional)"), "2100-12-31");
    }
    await fireEvent.press(screen.getByRole("button", { name: "Save expense" }));
    expect(callsTo(recurringPath, "POST")).toEqual([
      [recurringPath, { method: "POST", body: { template, start_date: localToday(), ...schedule } }],
    ]);
    expect(callsTo("/workspaces/w1/groups/g1/expenses", "POST")).toHaveLength(0);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/recurring"));
  });

  it("says a schedule whose reply was lost may have been saved", async () => {
    serve({
      extra: (path) => {
        if (path === recurringPath) throw new NetworkError("timeout");
        return undefined;
      },
    });
    await fillAndCheck();
    await fireEvent.press(screen.getByRole("radio", { name: "Daily" }));
    await fireEvent.changeText(screen.getByLabelText("First date"), localToday());
    await fireEvent.press(screen.getByRole("button", { name: "Save expense" }));
    expect(await screen.findByText(/it may have been saved/)).toBeTruthy();
    expect(screen.getByLabelText("Title").props.value).toBe("Rent");
    expect(callsTo(recurringPath, "POST")).toHaveLength(1);
  });

  it("shows what is wrong in the app's words and sends nothing", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Check split" }));
    expect(screen.getByText("Enter a title.")).toBeTruthy();
    expect(screen.getByText("Enter an amount.")).toBeTruthy();

    await fireEvent.changeText(screen.getByLabelText("Title"), "Hotel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500.555");
    expect(screen.getByText("Use at most 2 decimal places.")).toBeTruthy();
    expect(screen.queryByText("Enter a title.")).toBeNull();

    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("radio", { name: "Exact amounts" }));
    await fireEvent.changeText(screen.getByLabelText("Amount for You"), "1000");
    await fireEvent.changeText(screen.getByLabelText("Amount for Sana"), "400");
    expect(screen.getByText("Amounts add up to PKR 1,400.00, not PKR 1,500.00.")).toBeTruthy();

    await fireEvent.press(screen.getByRole("radio", { name: "Percentages" }));
    await fireEvent.changeText(screen.getByLabelText("Percent for You"), "60");
    await fireEvent.changeText(screen.getByLabelText("Percent for Sana"), "30");
    expect(screen.getByText("Percentages add up to 90%, not 100%.")).toBeTruthy();

    await fireEvent.press(screen.getByRole("radio", { name: "Several people" }));
    expect(screen.getByText("Enter what each person paid.")).toBeTruthy();

    await fireEvent.press(screen.getByRole("radio", { name: "Another day" }));
    await fireEvent.changeText(screen.getByLabelText("Date (YYYY-MM-DD)"), "1999-12-31");
    expect(screen.getByText("Use a date from 1 Jan 2000 onwards.")).toBeTruthy();

    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    expect(callsTo("/workspaces/w1/expenses/preview-split", "POST")).toHaveLength(0);
  });

  it("splits by shares among the people ticked, with someone else paying", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Fuel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "900.5");
    await fireEvent.press(screen.getByRole("radio", { name: "Food" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Yesterday" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Someone else paid" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Sana" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Shares" }));
    await fireEvent.changeText(screen.getByLabelText("Shares for You"), "2");
    await fireEvent.changeText(screen.getByLabelText("Shares for Sana"), "1.5");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/expenses/preview-split", {
      method: "POST",
      body: {
        group_id: "g1",
        amount: { amount: "900.50", currency: "PKR" },
        payers: [{ user_id: "u3", amount: "900.50" }],
        split: {
          method: "shares",
          participants: [
            { user_id: "u1", shares: "2" },
            { user_id: "u3", shares: "1.5" },
          ],
        },
      },
      signal: expect.any(AbortSignal),
    });
    // Unticking Sana changes the split, so it has to be checked again.
    await screen.findByRole("button", { name: "Save expense" });
    await fireEvent.press(screen.getByRole("checkbox", { name: "Sana" }));
    expect(screen.queryByRole("button", { name: "Save expense" })).toBeNull();
    expect(screen.queryByLabelText("Shares for Sana")).toBeNull();
  });

  it("keeps Save after a change that isn't about money", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Fuel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    await screen.findByRole("button", { name: "Save expense" });
    await fireEvent.changeText(screen.getByLabelText("Title"), "Fuel and snacks");
    expect(screen.getByRole("button", { name: "Save expense" })).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1600");
    expect(screen.queryByRole("button", { name: "Save expense" })).toBeNull();
  });

  it("shows a refused preview in the app's words", async () => {
    serve({
      extra: (path) => {
        if (path.endsWith("/preview-split")) {
          throw new ApiError(422, "invalid_expense", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Fuel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    expect(
      await screen.findByText(
        "Some details of this expense aren't right. Check them and try again.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save expense" })).toBeNull();
  });

  it("creates one expense when Save is pressed twice quickly", async () => {
    let release: (value: unknown) => void = () => {};
    serve({
      extra: (path, options) =>
        path === "/workspaces/w1/groups/g1/expenses" && options.method === "POST"
          ? new Promise((resolve) => {
              release = resolve;
            })
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Fuel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    const save = await screen.findByRole("button", { name: "Save expense" });
    await act(async () => {
      void fireEvent.press(save);
      void fireEvent.press(save);
      release(expense({ id: "e7" }));
    });
    expect(callsTo("/workspaces/w1/groups/g1/expenses", "POST")).toHaveLength(1);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e7"));
  });

  it("keeps the form when saving fails, to try again", async () => {
    let fail = true;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/groups/g1/expenses" && options.method === "POST" && fail) {
          fail = false;
          throw new ApiError(429, "rate_limited", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Fuel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Save expense" }));
    expect(await screen.findByText("Too many attempts. Wait a minute and try again.")).toBeTruthy();
    expect(screen.getByLabelText("Title").props.value).toBe("Fuel");
    await fireEvent.press(screen.getByRole("button", { name: "Save expense" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e7"));
  });

  it("retries a timed-out save with the same idempotency key, so it is added once", async () => {
    let fail = true;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/groups/g1/expenses" && options.method === "POST" && fail) {
          fail = false;
          throw new NetworkError("timeout");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Fuel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Save expense" }));
    expect(
      await screen.findByText("Can't reach QRZA. Check your connection and try again."),
    ).toBeTruthy();
    // Even after a change to the form, the retry carries the first try's key.
    await fireEvent.changeText(screen.getByLabelText("Title"), "Fuel and snacks");
    await fireEvent.press(screen.getByRole("button", { name: "Save expense" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e7"));
    const keys = callsTo("/workspaces/w1/groups/g1/expenses", "POST").map(
      (call) => (call[1] as RequestOptions).idempotencyKey,
    );
    expect(keys).toHaveLength(2);
    expect(keys[0]).toMatch(/^[A-Za-z0-9_-]{16,128}$/);
    expect(keys[1]).toBe(keys[0]);
  });

  it("says the expense was already saved when its key comes back as reused", async () => {
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/groups/g1/expenses" && options.method === "POST") {
          throw new ApiError(409, "idempotency_key_reused", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: newUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "Fuel");
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "1500");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Save expense" }));
    expect(
      await screen.findByText(
        "An expense from this screen was already saved. Check the group's expenses before adding another.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    expect(screen).toHavePathname(newUrl);
  });

  it.each([
    ["a Viewer", { role: "viewer" as Role }, "Viewers can see expenses but can't add them."],
    [
      "an archived group",
      { group: { ...trip, status: "archived" as const } },
      "This group is archived, so expenses can't be added.",
    ],
  ])("is closed to %s", async (_, setup, message) => {
    serve(setup);
    await renderRouter("src/app", { initialUrl: newUrl });
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.queryByLabelText("Title")).toBeNull();
    expect(screen.queryByRole("button", { name: "Check split" })).toBeNull();
  });

  it("is closed to someone not in the group", async () => {
    serve({
      extra: (path, options) =>
        path === "/workspaces/w1/groups/g1/participants" && !options.method
          ? { data: [person("u3", "Sana")], next_cursor: null }
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: newUrl });
    expect(
      await screen.findByText("Only people in this group can add expenses to it."),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Title")).toBeNull();
  });
});

describe("the group's Add expense button", () => {
  it("opens the form for someone who can add", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Add expense" }));
    await waitFor(() => expect(screen).toHavePathname(newUrl));
  });

  it("isn't offered to a Viewer", async () => {
    serve({ role: "viewer" });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    expect(await screen.findByText(/people in/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add expense" })).toBeNull();
  });
});

const editUrl = "/workspaces/w1/groups/g1/expenses/e1/edit";

describe("editing an expense", () => {
  it("is offered on the expense and opens the form filled in", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/expenses/e1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Edit expense" }));
    await waitFor(() => expect(screen).toHavePathname(editUrl));
    expect((await screen.findByLabelText("Title")).props.value).toBe("Dinner at Cafe Hunza");
    expect(screen.queryByRole("radio", { name: "Doesn't repeat" })).toBeNull();
    expect(screen.getByLabelText("Amount (PKR)").props.value).toBe("1500.00");
    expect(screen.getByLabelText("Notes (optional)").props.value).toBe("Apricot cake too");
    expect(screen.getByLabelText("Date (YYYY-MM-DD)").props.value).toBe("2026-11-02");
    expect(screen.getByLabelText("Percent for You").props.value).toBe("50");
    expect(screen.getByLabelText("Percent for Sana").props.value).toBe("50");
    expect(
      screen.getByRole("radio", { name: "Percentages" }).props.accessibilityState.checked,
    ).toBe(true);
    expect(screen.getByRole("radio", { name: "Food" }).props.accessibilityState.checked).toBe(true);
    expect(screen.getByRole("radio", { name: "I paid" }).props.accessibilityState.checked).toBe(
      true,
    );
  });

  it("isn't offered once money has been settled against it", async () => {
    serve({ current: expense({ has_completed_settlements: true }) });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/expenses/e1" });
    expect(await screen.findByText("Dinner at Cafe Hunza")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit expense" })).toBeNull();
  });

  it("saves with If-Match and the reason, then goes back to the expense", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: editUrl });
    await fireEvent.changeText(await screen.findByLabelText("Amount (PKR)"), "1600");
    await fireEvent.changeText(screen.getByLabelText("Percent for You"), "62.5");
    await fireEvent.changeText(screen.getByLabelText("Percent for Sana"), "37.5");
    await fireEvent.changeText(screen.getByLabelText("Why change it? (optional)"), " Tip added ");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Save changes" }));
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/expenses/e1", {
      method: "PUT",
      body: {
        title: "Dinner at Cafe Hunza",
        description: "Apricot cake too",
        category_id: "c2",
        expense_date: "2026-11-02",
        amount: { amount: "1600.00", currency: "PKR" },
        payers: [{ user_id: "u1", amount: "1600.00" }],
        split: {
          method: "percentage",
          participants: [
            { user_id: "u1", percent: "62.5" },
            { user_id: "u3", percent: "37.5" },
          ],
        },
        reason: "Tip added",
      },
      ifMatch: '"1"',
    });
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e1"));
  });

  it("says when someone else changed it, and fills the form from the new version", async () => {
    let changed = false;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/expenses/e1" && options.method === "PUT") {
          changed = true;
          throw new ApiError(412, "version_conflict", "server words");
        }
        if (path === "/workspaces/w1/expenses/e1" && !options.method && changed) {
          return expense({ title: "Dinner, corrected", revision_no: 2 });
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: editUrl });
    await fireEvent.changeText(await screen.findByLabelText("Title"), "My title");
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText(
        "Someone changed this expense. It has been reloaded, so check it and try again.",
      ),
    ).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByLabelText("Title").props.value).toBe("Dinner, corrected"),
    );
    expect(screen.queryByText("server words")).toBeNull();
    // The split checked against the old version can't save over the new one.
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
    expect(
      screen.getByText("Someone changed this expense. It has been reloaded, so check it and try again."),
    ).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    expect(await screen.findByRole("button", { name: "Save changes" })).toBeTruthy();
  });

  it("explains it can't be edited once money was settled against it", async () => {
    let settled = false;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/expenses/e1" && options.method === "PUT") {
          settled = true;
          throw new ApiError(409, "settlements_exist", "server words");
        }
        if (path === "/workspaces/w1/expenses/e1" && !options.method && settled) {
          return expense({ has_completed_settlements: true });
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: editUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Check split" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen.queryByLabelText("Title")).toBeNull());
    expect(
      screen.getAllByText(
        "Money has already been settled against this expense, so it can't be changed.",
      ).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText("server words")).toBeNull();
  });

  it("isn't open to a Member who didn't add it", async () => {
    serve({ current: expense({ created_by: { id: "u3", display_name: "Sana" } }) });
    await renderRouter("src/app", { initialUrl: editUrl });
    expect(
      await screen.findByText(
        "Only the person who added this expense, or a workspace Owner or Admin in the group, can edit it while the group is active.",
      ),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Title")).toBeNull();
  });

  it("asks to untick someone who has left the group", async () => {
    serve({
      current: expense({
        split_method: "equal",
        splits: [
          { user_id: "u1", share: "750.00" },
          { user_id: "u9", share: "750.00" },
        ],
      }),
    });
    await renderRouter("src/app", { initialUrl: editUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Check split" }));
    expect(
      screen.getByText("No longer in the group, so they can't be on this expense: untick them."),
    ).toBeTruthy();
    expect(callsTo("/workspaces/w1/expenses/preview-split", "POST")).toHaveLength(0);
    // The problem is read out with the box's name.
    const former = screen.getByRole("checkbox", {
      name: "Former participant, No longer in the group, so they can't be on this expense: untick them.",
    });
    await fireEvent.press(former);
    await fireEvent.press(screen.getByRole("button", { name: "Check split" }));
    expect(await screen.findByRole("button", { name: "Save changes" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Former participant" })).toBeTruthy();
  });

  describe("for an Owner who isn't in the group", () => {
    const elsewhere: Handler = (path, options) =>
      path === "/workspaces/w1/groups/g1/participants" && !options.method
        ? { data: [person("u3", "Sana")], next_cursor: null }
        : undefined;

    it("isn't offered on the expense, though reversing is", async () => {
      serve({ role: "owner", extra: elsewhere });
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/expenses/e1" });
      expect(await screen.findByRole("button", { name: "Reverse expense" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Edit expense" })).toBeNull();
    });

    it("is closed on the edit screen by the same rule", async () => {
      serve({ role: "owner", extra: elsewhere });
      await renderRouter("src/app", { initialUrl: editUrl });
      expect(
        await screen.findByText(
          "Only the person who added this expense, or a workspace Owner or Admin in the group, can edit it while the group is active.",
        ),
      ).toBeTruthy();
      expect(screen.queryByLabelText("Title")).toBeNull();
    });
  });

  describe("an expense not in the workspace's currency", () => {
    const dollars: Handler = (path, options) =>
      path === "/workspaces/w1" && !options.method
        ? workspaceAs("member", { base_currency: "USD" })
        : undefined;

    it("isn't offered for editing on the expense", async () => {
      serve({ extra: dollars });
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/expenses/e1" });
      expect(await screen.findByRole("button", { name: "Reverse expense" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Edit expense" })).toBeNull();
    });

    it("is blocked on the edit screen in the app's words", async () => {
      serve({ extra: dollars });
      await renderRouter("src/app", { initialUrl: editUrl });
      expect(
        await screen.findByText(
          "This expense is in PKR, but the workspace now uses USD, so it can't be edited.",
        ),
      ).toBeTruthy();
      expect(screen.queryByLabelText("Amount (PKR)")).toBeNull();
      expect(screen.queryByLabelText("Amount (USD)")).toBeNull();
    });
  });

  it("shows an archived category as the one picked", async () => {
    serve({ current: expense({ category: { id: "c9", name: "Snacks" } }) });
    await renderRouter("src/app", { initialUrl: editUrl });
    const archived = await screen.findByRole("radio", { name: "Snacks (archived)" });
    expect(archived.props.accessibilityState.checked).toBe(true);
    expect(screen.getByRole("radio", { name: "Food" }).props.accessibilityState.checked).toBe(
      false,
    );
  });

  it("names a category without a name Uncategorised", async () => {
    serve({ current: expense({ category: { id: "c9", name: null } }) });
    await renderRouter("src/app", { initialUrl: editUrl });
    const archived = await screen.findByRole("radio", { name: "Uncategorised" });
    expect(archived.props.accessibilityState.checked).toBe(true);
  });

  it("sends an unchanged split in its saved order", async () => {
    serve({
      current: expense({
        splits: [
          { user_id: "u3", share: "900.00", percent: "60.0000" },
          { user_id: "u1", share: "600.00", percent: "40.0000" },
        ],
      }),
    });
    await renderRouter("src/app", { initialUrl: editUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Check split" }));
    expect(callsTo("/workspaces/w1/expenses/preview-split", "POST")[0][1]?.body).toMatchObject({
      split: {
        method: "percentage",
        participants: [
          { user_id: "u3", percent: "60" },
          { user_id: "u1", percent: "40" },
        ],
      },
    });
  });
});
