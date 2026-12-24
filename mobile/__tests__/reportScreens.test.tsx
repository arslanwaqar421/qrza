import { fireEvent, renderRouter, screen } from "expo-router/testing-library";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { GroupReport, PersonalReport } from "../src/api/reports";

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
    onboarding_completed_at: "2026-12-18T00:00:00Z",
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
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

const personal: PersonalReport = {
  from: "2025-12-24",
  to: "2026-12-24",
  currency: "PKR",
  totals: { paid: "1500.00", share: "1000.00", net: "500.00" },
  by_month: [{ month: "2026-12", paid: "1500.00", share: "1000.00", net: "500.00" }],
  by_category: [
    { category: { id: "c1", name: null }, paid: "1500.00", share: "1000.00", net: "500.00" },
  ],
  settled: { paid: "0.00", received: "200.00" },
  outstanding: { owed_to_me: "0.00", i_owe: "75.00", net: "-75.00" },
};

const group: GroupReport = {
  from: "2025-12-24",
  to: "2026-12-24",
  currency: "PKR",
  group_id: "g1",
  totals: { expense_count: 2, amount: "900.00" },
  by_month: [{ month: "2026-12", expense_count: 2, amount: "900.00" }],
  by_category: [{ category: { id: "c1", name: "Food" }, expense_count: 2, amount: "900.00" }],
  people: [
    { person: { id: "u1", display_name: "Ayesha" }, paid: "900.00", share: "450.00", net: "450.00" },
    { person: { id: "u2", display_name: null }, paid: "0.00", share: "450.00", net: "-450.00" },
  ],
};

const PERSONAL = "/workspaces/w1/reports/personal";
const GROUP = "/workspaces/w1/reports/groups/g1";

function serve(handler: (path: string, options: RequestOptions) => unknown) {
  mockApi.handler = (path, options) => {
    const answer = handler(path, options);
    if (answer !== undefined) return answer;
    throw new Error(`unexpected GET ${path}`);
  };
}

const open = (url: string) => renderRouter("src/app", { initialUrl: url });
const reportCalls = () =>
  mockSession.authorized.mock.calls.filter(([path]) => path.includes("/reports/"));

afterEach(() => mockSession.authorized.mockClear());

describe("personal report", () => {
  it("shows totals, breakdowns, payments and what is open now", async () => {
    serve((path) => (path === PERSONAL ? personal : undefined));
    await open("/workspaces/w1/reports");
    expect(await screen.findByText("24 Dec 2025 to 24 Dec 2026")).toBeTruthy();
    expect(screen.getByText("Dec 2026")).toBeTruthy();
    expect(screen.getByText("Uncategorised")).toBeTruthy();
    expect(screen.getAllByText("Paid PKR 500.00 more than your share").length).toBe(3);
    expect(
      screen.getByLabelText(
        "Dec 2026: you paid PKR 1,500.00, your share was PKR 1,000.00. Paid PKR 500.00 more than your share.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByLabelText("You received PKR 200.00 in payments completed in this period."),
    ).toBeTruthy();
    expect(screen.getByText("This is today's balance, not the period's.")).toBeTruthy();
    expect(screen.getByText("You owe PKR 75.00")).toBeTruthy();
    expect(reportCalls()[0][1]?.query).toEqual({});
  });

  it("says a period is empty, keeping payments and what is open", async () => {
    serve((path) =>
      path === PERSONAL
        ? {
            ...personal,
            totals: { paid: "0.00", share: "0.00", net: "0.00" },
            by_month: [],
            by_category: [],
          }
        : undefined,
    );
    await open("/workspaces/w1/reports");
    expect(await screen.findByText("No expenses in this period.")).toBeTruthy();
    expect(screen.queryByText("By month")).toBeNull();
    expect(screen.getByText("Payments completed in this period")).toBeTruthy();
    expect(screen.getByText("Open now")).toBeTruthy();
  });

  it("sends custom dates only when applied and valid", async () => {
    serve((path) => (path === PERSONAL ? personal : undefined));
    await open("/workspaces/w1/reports");
    await screen.findByText("Dec 2026");
    await fireEvent.press(screen.getByRole("radio", { name: "Custom" }));
    expect(screen.queryByText("Dec 2026")).toBeNull();
    await fireEvent.changeText(screen.getByLabelText("From (YYYY-MM-DD)"), "2026-02-02");
    await fireEvent.changeText(screen.getByLabelText("To (YYYY-MM-DD)"), "2026-02-01");
    expect(reportCalls()).toHaveLength(1);
    await fireEvent.press(screen.getByRole("button", { name: "Apply" }));
    expect(screen.getByText("The end date can't be before the start date.")).toBeTruthy();
    expect(reportCalls()).toHaveLength(1);
    await fireEvent.changeText(screen.getByLabelText("To (YYYY-MM-DD)"), "2026-03-01");
    await fireEvent.press(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("Dec 2026")).toBeTruthy();
    expect(reportCalls()[1][1]?.query).toEqual({ from: "2026-02-02", to: "2026-03-01" });
  });

  it("drops the old period's figures when the new one fails to load", async () => {
    serve((path, options) => {
      if (path !== PERSONAL) return undefined;
      if (options.query?.from) throw new ApiError(503, "report_timeout", null);
      return personal;
    });
    await open("/workspaces/w1/reports");
    await screen.findByText("Dec 2026");
    await fireEvent.press(screen.getByRole("radio", { name: "This month" }));
    expect(
      await screen.findByText("The report took too long. Try a shorter period."),
    ).toBeTruthy();
    expect(screen.queryByText("Dec 2026")).toBeNull();
    expect(screen.queryByText("24 Dec 2025 to 24 Dec 2026")).toBeNull();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("group report", () => {
  it("shows totals, breakdowns and each person", async () => {
    serve((path) => (path === GROUP ? group : undefined));
    await open("/workspaces/w1/groups/g1/report");
    expect(await screen.findByText("Total spent")).toBeTruthy();
    expect(screen.getByText("Food")).toBeTruthy();
    expect(screen.getAllByText("PKR 900.00 · 2 expenses")).toHaveLength(2);
    expect(screen.getByText("You")).toBeTruthy();
    expect(
      screen.getByLabelText(
        "Former participant: paid PKR 0.00, their share was PKR 450.00. Paid PKR 450.00 less than their share.",
      ),
    ).toBeTruthy();
    expect(reportCalls()[0][1]?.query).toEqual({});
  });

  it("says a period is empty", async () => {
    serve((path) =>
      path === GROUP
        ? {
            ...group,
            totals: { expense_count: 0, amount: "0.00" },
            by_month: [],
            by_category: [],
            people: [],
          }
        : undefined,
    );
    await open("/workspaces/w1/groups/g1/report");
    expect(await screen.findByText("No expenses in this period.")).toBeTruthy();
    expect(screen.queryByText("By person")).toBeNull();
  });

  it("explains a group that can't be found", async () => {
    serve((path) => {
      if (path === GROUP) throw new ApiError(404, "not_found", null);
      return undefined;
    });
    await open("/workspaces/w1/groups/g1/report");
    expect(await screen.findByText(/We couldn't find that/)).toBeTruthy();
  });
});
