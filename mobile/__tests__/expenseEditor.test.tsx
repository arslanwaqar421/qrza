import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";

import { ApiError, NetworkError } from "../src/api/errors";
import type { Expense } from "../src/api/expenses";
import type { Group } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { Role, Workspace } from "../src/api/workspaces";
import { shiftMonth } from "../src/data/calendar";
import { formatDay, localToday, shiftDay } from "../src/data/dates";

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

const mockPick = jest.fn();
jest.mock("../src/data/pickImage", () => ({
  pickImage: (source: string) => mockPick(source),
}));
const mockUpload = jest.fn();
jest.mock("../src/api/files", () => ({
  ...jest.requireActual("../src/api/files"),
  uploadAndAttach: (options: unknown) => mockUpload(options),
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

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const radio = (name: string) => screen.getByRole("radio", { name });
const previewPath = "/workspaces/w1/expenses/preview-split";
const createPath = "/workspaces/w1/groups/g1/expenses";
const amount = () => screen.getByLabelText("Amount (PKR)");

async function openNew() {
  await renderRouter("src/app", { initialUrl: newUrl });
  await screen.findByLabelText("Title");
}

/** Open one of the rows under More. */
async function openMore(row: RegExp) {
  await fireEvent.press(button(/^More/));
  await fireEvent.press(button(row));
}

describe("adding an expense", () => {
  const ledger = {
    amount: { amount: "1500.00", currency: "PKR" },
    payers: [{ user_id: "u1", amount: "1500.00" }],
    split: { method: "equal", participants: [{ user_id: "u1" }, { user_id: "u3" }] },
  };

  it("takes an amount and a title, shows the server's shares, and saves", async () => {
    serve();
    await openNew();
    for (const key of ["1", "5", "0", "0"]) await fireEvent.press(button(key));
    expect(amount().props.value).toBe("1,500");
    await fireEvent.changeText(screen.getByLabelText("Title"), "  Jeep to Khunjerab ");
    // Without being asked, once the amount stops changing.
    expect(await screen.findAllByText("750")).toHaveLength(2);
    expect(callsTo(previewPath, "POST")).toEqual([
      [
        previewPath,
        {
          method: "POST",
          body: { group_id: "g1", ...ledger },
          signal: expect.any(AbortSignal),
        },
      ],
    ]);

    await fireEvent.press(button("Add expense"));
    expect(mockSession.authorized).toHaveBeenCalledWith(createPath, {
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

  it("erases a digit, or all of them when held", async () => {
    serve();
    await openNew();
    await fireEvent.changeText(amount(), "1500");
    await fireEvent.press(button("Erase"));
    expect(amount().props.value).toBe("150");
    await fireEvent(button("Erase"), "longPress");
    expect(amount().props.value).toBe("");
  });

  it("checks the split first when Add is pressed before the shares show", async () => {
    let answer: (value: unknown) => void = () => {};
    serve({
      extra: (path) =>
        path === previewPath
          ? new Promise((resolve) => {
              answer = resolve;
            })
          : undefined,
    });
    await fill();
    await act(async () => {
      void fireEvent.press(button("Add expense"));
    });
    expect(callsTo(previewPath, "POST")).toHaveLength(1);
    expect(callsTo(createPath, "POST")).toHaveLength(0);
    await act(async () =>
      answer({
        currency: "PKR",
        shares: [
          { user_id: "u1", share: "750.00" },
          { user_id: "u3", share: "750.00" },
        ],
        debts: [],
      }),
    );
    await waitFor(() => expect(callsTo(createPath, "POST")).toHaveLength(1));
  });

  async function fill(title = "Rent") {
    await openNew();
    await fireEvent.changeText(screen.getByLabelText("Title"), title);
    await fireEvent.changeText(amount(), "1500");
  }

  const recurringPath = "/workspaces/w1/groups/g1/recurring-expenses";
  const template = { title: "Rent", description: null, category_id: "c1", ...ledger };

  function serveSchedules() {
    serve({
      extra: (path, options) =>
        path === recurringPath
          ? options.method
            ? { id: "r1" }
            : { data: [], next_cursor: null }
          : undefined,
    });
  }

  it("repeats an expense every so often until a day, and opens the list", async () => {
    serveSchedules();
    await fill();
    await openMore(/^Repeat/);
    await fireEvent.press(radio("Monthly"));
    await fireEvent.press(button("Less often"));
    expect(screen.getAllByText("Every 2 months")).toHaveLength(2);
    await fireEvent.press(button("Add an end date"));
    await fireEvent.press(button("Next month"));
    const last = `${shiftMonth(localToday().slice(0, 7), 1)}-15`;
    await fireEvent.press(button(formatDay(last)));
    expect(button("Date, Every 2 months")).toBeTruthy();
    await fireEvent.press(button("Schedule expense"));
    await waitFor(() =>
      expect(callsTo(recurringPath, "POST")).toEqual([
        [
          recurringPath,
          {
            method: "POST",
            body: {
              template,
              rule: "monthly",
              interval: 2,
              start_date: localToday(),
              end_date: last,
            },
          },
        ],
      ]),
    );
    expect(callsTo(createPath, "POST")).toHaveLength(0);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/recurring"));
  });

  it("schedules it once for a later day, tomorrow unless another is picked", async () => {
    serveSchedules();
    await fill();
    await openMore(/^Repeat/);
    await fireEvent.press(radio("Once on a later date"));
    expect(screen.queryByRole("button", { name: "Add an end date" })).toBeNull();
    await fireEvent.press(button("Schedule expense"));
    await waitFor(() =>
      expect(callsTo(recurringPath, "POST")[0]?.[1]?.body).toEqual({
        template,
        rule: "once",
        interval: 1,
        start_date: shiftDay(localToday(), 1),
        end_date: null,
      }),
    );
  });

  it("says a schedule whose reply was lost may have been saved", async () => {
    serve({
      extra: (path) => {
        if (path === recurringPath) throw new NetworkError("timeout");
        return undefined;
      },
    });
    await fill();
    await openMore(/^Repeat/);
    await fireEvent.press(radio("Daily"));
    await fireEvent.press(button("Schedule expense"));
    expect(await screen.findByText(/it may have been saved/)).toBeTruthy();
    expect(screen.getByLabelText("Title").props.value).toBe("Rent");
    expect(callsTo(recurringPath, "POST")).toHaveLength(1);
  });

  it("shows what is wrong in the app's words, and sends nothing", async () => {
    serve();
    await openNew();
    await fireEvent.press(button("Add expense"));
    expect(screen.getByText("Enter a title.")).toBeTruthy();
    expect(screen.getByText("Enter an amount.")).toBeTruthy();

    await fireEvent.changeText(screen.getByLabelText("Title"), "Hotel");
    await fireEvent.changeText(amount(), "1500.555");
    expect(screen.getByText("Use at most 2 decimal places.")).toBeTruthy();
    expect(screen.queryByText("Enter a title.")).toBeNull();
    await fireEvent.changeText(amount(), "1500");

    await fireEvent.press(button("Split, Split equally"));
    await fireEvent.press(radio("Exact amounts"));
    await fireEvent.changeText(screen.getByLabelText("Amount for You"), "1000");
    await fireEvent.changeText(screen.getByLabelText("Amount for Sana"), "400");
    expect(screen.getByText("Amounts add up to PKR 1,400.00, not PKR 1,500.00.")).toBeTruthy();
    await fireEvent.press(radio("Percentages"));
    await fireEvent.changeText(screen.getByLabelText("Percent for You"), "60");
    await fireEvent.changeText(screen.getByLabelText("Percent for Sana"), "30");
    expect(screen.getByText("Percentages add up to 90%, not 100%.")).toBeTruthy();
    await fireEvent.press(button("Add expense"));
    expect(callsTo(createPath, "POST")).toHaveLength(0);
  });

  it("opens the part with the first problem", async () => {
    serve();
    await fill();
    await fireEvent.press(button("Paid by, You paid"));
    await fireEvent.press(radio("Several people"));
    // Another part is open when Add is pressed.
    await fireEvent.press(button("Date, Today"));
    expect(screen.queryByLabelText("Sana paid")).toBeNull();
    await fireEvent.press(button("Add expense"));
    expect(screen.getByLabelText("Sana paid")).toBeTruthy();
    expect(screen.getByText("Enter what each person paid.")).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Sana paid"), "1500");
    await fireEvent.press(button("Add expense"));
    await waitFor(() => expect(callsTo(createPath, "POST")).toHaveLength(1));
    expect(callsTo(createPath, "POST")[0][1]?.body).toMatchObject({
      payers: [{ user_id: "u3", amount: "1500.00" }],
    });
  });

  it("splits by shares, with someone else paying, on another day and category", async () => {
    serve();
    await openNew();
    await fireEvent.changeText(screen.getByLabelText("Title"), "Fuel");
    await fireEvent.changeText(amount(), "900.5");
    await openMore(/^Category, General/);
    await fireEvent.press(radio("Food"));
    await fireEvent.press(button("Date, Today"));
    await fireEvent.press(radio("Another day"));
    await fireEvent.press(button("Previous month"));
    const day = `${shiftMonth(localToday().slice(0, 7), -1)}-07`;
    await fireEvent.press(button(formatDay(day)));
    await fireEvent.press(button("Paid by, You paid"));
    await fireEvent.press(radio("Sana"));
    expect(button("Paid by, Sana paid")).toBeTruthy();
    await fireEvent.press(button("Split, Split equally"));
    await fireEvent.press(radio("Shares"));
    await fireEvent.changeText(screen.getByLabelText("Shares for You"), "2");
    await fireEvent.changeText(screen.getByLabelText("Shares for Sana"), "1.5");
    await openMore(/^Notes/);
    await fireEvent.changeText(screen.getByLabelText("Notes (optional)"), "Full tank");
    await fireEvent.press(button("Add expense"));
    await waitFor(() => expect(callsTo(createPath, "POST")).toHaveLength(1));
    expect(callsTo(createPath, "POST")[0][1]?.body).toEqual({
      title: "Fuel",
      description: "Full tank",
      category_id: "c2",
      expense_date: day,
      amount: { amount: "900.50", currency: "PKR" },
      payers: [{ user_id: "u3", amount: "900.50" }],
      split: {
        method: "shares",
        participants: [
          { user_id: "u1", shares: "2" },
          { user_id: "u3", shares: "1.5" },
        ],
      },
    });
  });

  it("leaves someone out with a tap, and asks for the shares again", async () => {
    serve();
    await fill();
    expect(await screen.findAllByText("750")).toHaveLength(2);
    await fireEvent.press(screen.getByRole("checkbox", { name: "Sana" }));
    expect(screen.getByText("Not in")).toBeTruthy();
    // The old shares are gone at once.
    expect(screen.queryByText("750")).toBeNull();
    await waitFor(() => expect(callsTo(previewPath, "POST")).toHaveLength(2));
    expect(callsTo(previewPath, "POST")[1][1]?.body).toMatchObject({
      split: { method: "equal", participants: [{ user_id: "u1" }] },
    });
  });

  it("asks for the shares once for a run of keys, and not for words", async () => {
    serve();
    await openNew();
    for (const key of ["1", "5", "0", "0"]) await fireEvent.press(button(key));
    await screen.findAllByText("750");
    await fireEvent.changeText(screen.getByLabelText("Title"), "Fuel and snacks");
    await act(async () => jest.advanceTimersByTime(1000));
    expect(callsTo(previewPath, "POST")).toHaveLength(1);
  });

  it("says why the split was refused, and doesn't add the expense", async () => {
    serve({
      extra: (path) => {
        if (path === previewPath) throw new ApiError(422, "invalid_expense", "server words");
        return undefined;
      },
    });
    await fill();
    await fireEvent.press(button("Add expense"));
    expect(
      await screen.findByText(
        "Some details of this expense aren't right. Check them and try again.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    expect(callsTo(createPath, "POST")).toHaveLength(0);
  });

  it("creates one expense when Add is pressed twice quickly", async () => {
    let release: (value: unknown) => void = () => {};
    serve({
      extra: (path, options) =>
        path === createPath && options.method === "POST"
          ? new Promise((resolve) => {
              release = resolve;
            })
          : undefined,
    });
    await fill("Fuel");
    await screen.findAllByText("750");
    const save = button("Add expense");
    await act(async () => {
      void fireEvent.press(save);
      void fireEvent.press(save);
      await Promise.resolve();
      release(expense({ id: "e7" }));
    });
    expect(callsTo(createPath, "POST")).toHaveLength(1);
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e7"));
  });

  it("keeps the form when saving fails, and a retry carries the same key", async () => {
    let fail = true;
    serve({
      extra: (path, options) => {
        if (path === createPath && options.method === "POST" && fail) {
          fail = false;
          throw new NetworkError("timeout");
        }
        return undefined;
      },
    });
    await fill("Fuel");
    await fireEvent.press(button("Add expense"));
    expect(
      await screen.findByText("Can't reach QRZA. Check your connection and try again."),
    ).toBeTruthy();
    expect(screen.getByLabelText("Title").props.value).toBe("Fuel");
    // Even after a change to the form, so it is added once.
    await fireEvent.changeText(screen.getByLabelText("Title"), "Fuel and snacks");
    await fireEvent.press(button("Add expense"));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/e7"));
    const keys = callsTo(createPath, "POST").map(
      (call) => (call[1] as RequestOptions).idempotencyKey,
    );
    expect(keys).toHaveLength(2);
    expect(keys[0]).toMatch(/^[A-Za-z0-9_-]{16,128}$/);
    expect(keys[1]).toBe(keys[0]);
  });

  it("says the expense was already saved when its key comes back as reused", async () => {
    serve({
      extra: (path, options) => {
        if (path === createPath && options.method === "POST") {
          throw new ApiError(409, "idempotency_key_reused", "server words");
        }
        return undefined;
      },
    });
    await fill("Fuel");
    await fireEvent.press(button("Add expense"));
    expect(
      await screen.findByText(
        "An expense from this screen was already saved. Check the group's expenses before adding another.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    expect(screen).toHavePathname(newUrl);
  });

  it("uploads a receipt picked before saving once the expense is there", async () => {
    mockPick.mockResolvedValue({
      status: "picked",
      image: { uri: "file:///r.jpg", type: "image/jpeg", size: 2 * 1024 * 1024 },
    });
    mockUpload.mockResolvedValue({ status: "attached" });
    serve();
    await fill();
    await openMore(/^Receipt, Add/);
    await fireEvent.press(button("Choose from photos"));
    expect(await screen.findByLabelText("Receipt, Added, 2.0 MB")).toBeTruthy();
    expect(mockUpload).not.toHaveBeenCalled();
    await fireEvent.press(button("Add expense"));
    await waitFor(() => expect(mockUpload).toHaveBeenCalledTimes(1));
    expect(mockUpload.mock.calls[0][0]).toMatchObject({
      workspaceId: "w1",
      purpose: "expense_receipt",
      target: { kind: "expenses", id: "e7" },
      image: { uri: "file:///r.jpg" },
    });
  });

  it("says why a receipt can't be used", async () => {
    mockPick.mockResolvedValue({ status: "refused", message: "That image is over 10 MB." });
    serve();
    await fill();
    await openMore(/^Receipt, Add/);
    await fireEvent.press(button("Take a photo"));
    expect(await screen.findByText("That image is over 10 MB.")).toBeTruthy();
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
    expect(screen.queryByRole("button", { name: "Add expense" })).toBeNull();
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
    expect(amount().props.value).toBe("1,500.00");
    expect(button("Paid by, You paid")).toBeTruthy();
    expect(button("Date, 2 Nov 2026")).toBeTruthy();
    await fireEvent.press(button("Split, By percent"));
    expect(screen.getByLabelText("Percent for You").props.value).toBe("50");
    expect(screen.getByLabelText("Percent for Sana").props.value).toBe("50");
    expect(radio("Percentages").props.accessibilityState.checked).toBe(true);
    await fireEvent.press(button("More"));
    expect(button("Category, Food")).toBeTruthy();
    // It isn't scheduled again, and its receipts are on its own screen.
    expect(screen.queryByRole("button", { name: /^Repeat/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Receipt/ })).toBeNull();
    await fireEvent.press(button("Notes, Apricot cake too"));
    expect(screen.getByLabelText("Notes (optional)").props.value).toBe("Apricot cake too");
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
    await fireEvent.press(button("Split, By percent"));
    await fireEvent.changeText(screen.getByLabelText("Percent for You"), "62.5");
    await fireEvent.changeText(screen.getByLabelText("Percent for Sana"), "37.5");
    await openMore(/^Reason/);
    await fireEvent.changeText(screen.getByLabelText("Why change it? (optional)"), " Tip added ");
    await fireEvent.press(await screen.findByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(callsTo("/workspaces/w1/expenses/e1", "PUT")).toHaveLength(1));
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
    expect(
      screen.getByText("Someone changed this expense. It has been reloaded, so check it and try again."),
    ).toBeTruthy();
    // Saved against the version now shown, with its split checked again.
    await waitFor(() => expect(callsTo(previewPath, "POST").length).toBeGreaterThan(1));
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

  it("asks to take off someone who has left the group", async () => {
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
    const left = "No longer in the group, so they can't be on this expense: tap them to take them off.";
    expect(await screen.findByText(`Former participant: ${left}`)).toBeTruthy();
    await fireEvent.press(button("Save changes"));
    expect(callsTo(previewPath, "POST")).toHaveLength(0);
    // The problem is read out with the name.
    await fireEvent.press(screen.getByRole("checkbox", { name: `Former participant, ${left}` }));
    await fireEvent.press(button("Save changes"));
    await waitFor(() => expect(callsTo("/workspaces/w1/expenses/e1", "PUT")).toHaveLength(1));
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
    await screen.findByLabelText("Title");
    await openMore(/^Category, Snacks \(archived\)/);
    const archived = await screen.findByRole("radio", { name: "Snacks (archived)" });
    expect(archived.props.accessibilityState.checked).toBe(true);
    expect(screen.getByRole("radio", { name: "Food" }).props.accessibilityState.checked).toBe(
      false,
    );
  });

  it("names a category without a name Uncategorised", async () => {
    serve({ current: expense({ category: { id: "c9", name: null } }) });
    await renderRouter("src/app", { initialUrl: editUrl });
    await screen.findByLabelText("Title");
    await openMore(/^Category, Uncategorised/);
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
    await waitFor(() => expect(callsTo(previewPath, "POST")).toHaveLength(1));
    expect(callsTo(previewPath, "POST")[0][1]?.body).toMatchObject({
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
