import { fireEvent, renderRouter, screen, waitFor, within } from "expo-router/testing-library";

import type { DebtView } from "../src/api/debts";
import { ApiError } from "../src/api/errors";
import type { ExpenseSummary } from "../src/api/expenses";
import type { RequestOptions } from "../src/api/http";
import { groupByDay, myPart, whoPaid } from "../src/data/expenseText";
import { dayHeading } from "../src/data/dates";
import { emptyHome } from "./emptyHome";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "bilal@example.com",
    display_name: "Bilal",
    email_verified_at: "2026-12-18T00:00:00Z",
    onboarding_completed_at: "2026-12-18T00:00:00Z",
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

const NAMES: Record<string, string> = {
  u1: "Bilal",
  u2: "Usman Raza",
  u3: "Ayesha Khan",
  u4: "Sana Malik",
  u5: "Omar Ali",
};
const ref = (id: string) => ({ id, display_name: NAMES[id] });

function debt(from: string, to: string, amount: string, id = `${from}-${to}`): DebtView {
  const money = { amount, currency: "PKR" };
  return {
    id,
    group_id: "g1",
    expense_id: "e1",
    expense_title: "Jeep",
    debtor: ref(from),
    creditor: ref(to),
    original: money,
    current: money,
    outstanding: money,
    status: "open",
    created_at: "2026-12-18T00:00:00Z",
    settled_at: null,
  };
}

function expense(id: string, extra: Partial<ExpenseSummary> = {}): ExpenseSummary {
  return {
    id,
    group_id: "g1",
    status: "active",
    title: `Expense ${id}`,
    amount: { amount: "3200.00", currency: "PKR" },
    category: { id: "c1", name: "Food & Dining" },
    expense_date: "2026-12-17",
    split_method: "equal",
    revision_no: 1,
    version: 1,
    created_by: ref("u3"),
    paid_by: ref("u3"),
    payer_count: 1,
    my_share: "800.00",
    my_net: "-800.00",
    created_at: "2026-12-17T10:00:00Z",
    updated_at: "2026-12-17T10:00:00Z",
    ...extra,
  };
}

type Setup = {
  debts?: DebtView[];
  net?: string;
  expenses?: ExpenseSummary[];
  people?: string[];
  groupStatus?: "active" | "archived";
  extra?: Handler;
};

function serve({
  debts = [],
  net = "0.00",
  expenses = [],
  people = ["u1", "u2", "u3", "u4"],
  groupStatus = "active",
  extra,
}: Setup = {}) {
  const page = (data: unknown[]) => ({ data, next_cursor: null });
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    switch (`${options.method ?? "GET"} ${path}`) {
      case "GET /workspaces/w1":
        return {
          id: "w1",
          name: "Friends",
          type: "organization",
          base_currency: "PKR",
          settlement_policy: "automatic",
          status: "active",
          role: "member",
        };
      case "GET /workspaces/w1/groups/g1":
        return {
          id: "g1",
          name: "Hunza trip",
          description: null,
          status: groupStatus,
          created_by: "u1",
          version: 1,
          is_manager: true,
        };
      case "GET /workspaces/w1/groups/g1/participants":
        return page(
          people.map((id) => ({
            user_id: id,
            display_name: NAMES[id],
            role: id === "u1" ? "manager" : id === "u4" ? "external" : "member",
            status: "active",
            joined_at: "2026-12-18T00:00:00Z",
          })),
        );
      case "GET /workspaces/w1/groups/g1/balances":
        return {
          currency: "PKR",
          items: [
            { user_id: "u1", display_name: "Bilal", net },
            { user_id: "u2", display_name: "Usman Raza", net: "-6000.00" },
          ],
        };
      case "GET /workspaces/w1/groups/g1/expenses":
        return page(expenses);
      case "GET /workspaces/w1/settlements":
        return page([]);
      case "GET /workspaces/w1/debts":
        return page(options.query?.status === "open" ? debts : []);
      case "GET /workspaces/w1/groups":
        return page([{ id: "g1", name: "Hunza trip", status: "active" }]);
      case "GET /me/home":
        return emptyHome;
      case "GET /me/workspaces":
        return page([]);
      default:
        throw new ApiError(404, "not_found", null);
    }
  };
}

const open = () => renderRouter("./src/app", { initialUrl: "/workspaces/w1/groups/g1" });
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const threeOwe = [debt("u4", "u1", "3000.00"), debt("u2", "u1", "6000.00"), debt("u3", "u1", "5200.00")];

afterEach(() => mockSession.authorized.mockClear());

describe("the top of a group", () => {
  it("says who it is with and where the person stands", async () => {
    serve({ net: "14200.00", debts: threeOwe });
    await open();
    expect(await screen.findByText("4 people in Friends")).toBeOnTheScreen();
    expect(await screen.findByText("You get back")).toBeOnTheScreen();
    expect(screen.getByLabelText("PKR 14,200")).toBeOnTheScreen();
  });

  it("shows who owes most first, and picking one is the way to record their payment", async () => {
    serve({ net: "14200.00", debts: threeOwe });
    await open();
    const usman = await screen.findByLabelText("Usman Raza owes you PKR 6,000");
    const labels = screen
      .getAllByLabelText(/owes you PKR/)
      .map((segment) => segment.props.accessibilityLabel);
    expect(labels).toEqual([
      "Usman Raza owes you PKR 6,000",
      "Ayesha Khan owes you PKR 5,200",
      "Sana Malik owes you PKR 3,000",
    ]);
    await fireEvent.press(usman);
    expect(screen.getByText("Usman Raza owes you")).toBeOnTheScreen();
    expect(screen.getByLabelText("PKR 6,000")).toBeOnTheScreen();
    await fireEvent.press(button("Record payment from Usman Raza"));
    // One debt between them: straight to it.
    expect(screen).toHavePathname("/workspaces/w1/settle/pay/u2-u1");
  });

  it("goes back to everyone when the person is picked again", async () => {
    serve({ net: "14200.00", debts: threeOwe });
    await open();
    await fireEvent.press(await screen.findByLabelText("Usman Raza owes you PKR 6,000"));
    await fireEvent.press(screen.getByLabelText("Usman Raza owes you PKR 6,000"));
    expect(screen.getByLabelText("PKR 14,200")).toBeOnTheScreen();
    await fireEvent.press(button("Settle up"));
    expect(screen).toHavePathname("/workspaces/w1/settle");
    expect(screen).toHaveSearchParams({ workspaceId: "w1", groupId: "g1" });
  });

  it("offers to pay someone owed, with every debt when there are several", async () => {
    serve({
      net: "-900.00",
      debts: [debt("u1", "u3", "400.00", "d1"), debt("u1", "u3", "500.00", "d2")],
    });
    await open();
    expect(await screen.findByText("You owe")).toBeOnTheScreen();
    await fireEvent.press(await screen.findByLabelText("You owe Ayesha Khan PKR 900"));
    await fireEvent.press(button("Pay Ayesha Khan"));
    expect(screen).toHavePathname("/workspaces/w1/settle");
    expect(await screen.findByRole("button", { name: /^Ayesha Khan/, expanded: true })).toBeOnTheScreen();
  });

  it("keeps the rest of a long list one tap away", async () => {
    serve({
      net: "14700.00",
      debts: [...threeOwe, debt("u5", "u1", "500.00")],
      people: ["u1", "u2", "u3", "u4", "u5"],
    });
    await open();
    await fireEvent.press(await screen.findByLabelText("1 more person"));
    expect(screen.getByRole("tab", { name: "People", selected: true })).toBeOnTheScreen();
  });

  it("asks for no payment when all is settled", async () => {
    serve();
    await open();
    expect(await screen.findByText("All settled up")).toBeOnTheScreen();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Settle up" })).toBeNull());
  });

  it("suggests adding people to a group of one", async () => {
    serve({ people: ["u1"] });
    await open();
    expect(await screen.findByText("Just you in Friends")).toBeOnTheScreen();
    await fireEvent.press(button("Add people"));
    expect(screen).toHavePathname("/workspaces/w1/groups/g1/add-people");
  });
});

describe("a group's lists", () => {
  it("shows expenses by day, with who paid and what is mine", async () => {
    serve({
      expenses: [
        expense("e1", { title: "Dinner" }),
        expense("e2", {
          title: "Jeep hire",
          amount: { amount: "24000.00", currency: "PKR" },
          paid_by: ref("u1"),
          my_share: "6000.00",
          my_net: "18000.00",
        }),
        expense("e3", { title: "Fuel", expense_date: "2026-12-16" }),
      ],
    });
    await open();
    expect(
      await screen.findByLabelText("Dinner, Ayesha Khan paid PKR 3,200, your share PKR 800"),
    ).toBeOnTheScreen();
    expect(
      screen.getByLabelText("Jeep hire, You paid PKR 24,000, you lent PKR 18,000"),
    ).toBeOnTheScreen();
    expect(screen.getAllByRole("header", { name: /Dec 2026$/ })).toHaveLength(2);
  });

  it("reads payments only once asked for", async () => {
    serve();
    await open();
    await screen.findByText(/^No expenses yet/);
    const asked = () =>
      mockSession.authorized.mock.calls.some(([path]) => path === "/workspaces/w1/settlements");
    expect(asked()).toBe(false);
    await fireEvent.press(screen.getByRole("tab", { name: "Payments" }));
    expect(await screen.findByText("No payments recorded in this group yet.")).toBeOnTheScreen();
    expect(asked()).toBe(true);
  });

  it("shows people with their role and balance", async () => {
    serve({ net: "6000.00", debts: [debt("u2", "u1", "6000.00")] });
    await open();
    await fireEvent.press(await screen.findByRole("tab", { name: "People" }));
    expect(screen.getByLabelText("You, Manager, get back PKR 6,000")).toBeOnTheScreen();
    expect(screen.getByLabelText("Usman Raza, Member, owes PKR 6,000")).toBeOnTheScreen();
    expect(screen.getByLabelText("Sana Malik, Guest, settled up")).toBeOnTheScreen();
  });
});

describe("a group's options", () => {
  it.each([
    ["Activity", "activity"],
    ["Report", "report"],
    ["Recurring expenses", "recurring"],
    ["Add people", "add-people"],
    ["Group settings", "settings"],
  ])("lead to %s", async (name, path) => {
    serve();
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Group options" }));
    const sheet = within(screen.getByTestId("sheet"));
    await fireEvent.press(sheet.getByRole("button", { name }));
    await waitFor(() => expect(screen).toHavePathname(`/workspaces/w1/groups/g1/${path}`));
    expect(screen.queryByTestId("sheet")).toBeNull();
  });
});

describe("the bar at the bottom of a group", () => {
  it("adds an expense to this group, and leads back to the tabs", async () => {
    serve();
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Add expense" }));
    expect(screen).toHavePathname("/workspaces/w1/groups/g1/expenses/new");
  });

  it.each([
    ["Home", "/"],
    ["Groups", "/groups"],
    ["You", "/account"],
  ])("opens %s", async (name, path) => {
    serve();
    await open();
    await fireEvent.press(await screen.findByRole("tab", { name }));
    await waitFor(() => expect(screen).toHavePathname(path));
  });

  it("offers no expense in an archived group", async () => {
    serve({ groupStatus: "archived" });
    await open();
    expect(await screen.findByText("Archived: read only")).toBeOnTheScreen();
    await screen.findByText("4 people in Friends");
    expect(screen.queryByRole("button", { name: "Add expense" })).toBeNull();
  });
});

describe("an expense in a line", () => {
  const base = expense("e1");
  it.each([
    [{}, { word: "your share", amount: "PKR 800", tone: "owe" }],
    [{ my_net: "2400.00" }, { word: "you lent", amount: "PKR 2,400", tone: "owed" }],
    [{ my_net: "-300.00" }, { word: "you borrowed", amount: "PKR 300", tone: "owe" }],
    [{ my_net: "0.00" }, { word: "your share", amount: "PKR 800", tone: "none" }],
    [{ my_net: "0.00", my_share: "0.00" }, { word: "not involved", tone: "none" }],
    [{ status: "reversed" as const }, { word: "reversed", tone: "none" }],
    [{ my_net: "1e3" }, { word: "unavailable", tone: "none" }],
    [{ my_share: "-1.00" }, { word: "unavailable", tone: "none" }],
  ])("says what is mine %#", (over, said) => {
    expect(myPart({ ...base, ...over })).toEqual(said);
  });

  it("says who paid", () => {
    expect(whoPaid(base, "u1")).toBe("Ayesha Khan paid PKR 3,200");
    expect(whoPaid(base, "u3")).toBe("You paid PKR 3,200");
    expect(whoPaid({ ...base, payer_count: 2 }, "u3")).toBe("You and 1 other paid PKR 3,200");
    expect(whoPaid({ ...base, payer_count: 3 }, "u1")).toBe(
      "Ayesha Khan and 2 others paid PKR 3,200",
    );
    expect(whoPaid({ ...base, paid_by: null }, "u1")).toBe("PKR 3,200");
  });

  it("goes under its day", () => {
    const days = groupByDay([base, expense("e2"), expense("e3", { expense_date: "2026-12-16" })]);
    expect(days.map(({ day, items }) => [day, items.length])).toEqual([
      ["2026-12-17", 2],
      ["2026-12-16", 1],
    ]);
    expect(dayHeading("2026-12-25", "2026-12-25")).toBe("Today");
    expect(dayHeading("2026-12-31", "2027-01-01")).toBe("Yesterday");
    expect(dayHeading("2026-12-17", "2026-12-25")).toBe("17 Dec 2026");
  });
});
