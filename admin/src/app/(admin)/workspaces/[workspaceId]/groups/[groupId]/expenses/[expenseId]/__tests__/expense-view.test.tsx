// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Expense, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { ExpenseView } from "../expense-view";

const EXPENSE_ID = "3b8f2c4d-5e6a-4b7c-8d9e-0f1a2b3c4d5e";
let expenseId = EXPENSE_ID;
vi.mock("next/navigation", () => ({ useParams: () => ({ expenseId }) }));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  expenseId = EXPENSE_ID;
  vi.restoreAllMocks();
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const PEOPLE = {
  data: [
    { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u2", display_name: "Sana", role: "member", status: "left", joined_at: "2026-12-01T00:00:00Z" },
  ],
  next_cursor: null,
};

function expense(overrides: Partial<Expense> = {}): Expense {
  return {
    id: EXPENSE_ID,
    group_id: GROUP_ID,
    status: "active",
    title: "Dinner",
    amount: { amount: "3000.00", currency: "PKR" },
    category: { id: "c1", name: "Food" },
    expense_date: "2026-12-17",
    split_method: "percentage",
    revision_no: 2,
    version: 2,
    created_by: { id: "me", display_name: "Arslan" },
    my_share: "1800.00",
    my_net: "1200.00",
    created_at: "2026-12-17T10:00:00Z",
    updated_at: "2026-12-17T11:00:00Z",
    description: null,
    payers: [{ user_id: "me", amount: "3000.00" }],
    splits: [
      { user_id: "me", share: "1800.00", amount: null, percent: "60.0000", shares: null },
      { user_id: "u2", share: "1200.00", amount: null, percent: "40.0000", shares: null },
    ],
    debts: [
      { id: "d1", debtor_id: "u2", creditor_id: "me", original: "1200.00", outstanding: "1200.00", status: "open" },
    ],
    has_completed_settlements: false,
    ...overrides,
  };
}

const HISTORY = {
  items: [
    {
      revision_no: 1,
      kind: "original",
      title: "Dinner",
      description: null,
      amount: { amount: "2500.00", currency: "PKR" },
      category_id: "c1",
      expense_date: "2026-12-17",
      split_method: "equal",
      reason: null,
      created_by: { id: "me", display_name: "Arslan" },
      created_at: "2026-12-17T10:00:00Z",
      payers: [],
      splits: [],
    },
    {
      revision_no: 2,
      kind: "edit",
      title: "Dinner",
      description: null,
      amount: { amount: "3000.00", currency: "PKR" },
      category_id: "c1",
      expense_date: "2026-12-17",
      split_method: "percentage",
      reason: "Forgot the tip",
      created_by: { id: "me", display_name: "Arslan" },
      created_at: "2026-12-17T11:00:00Z",
      payers: [],
      splits: [],
    },
  ],
};

function wrap(children: ReactNode, ws: Workspace = workspace(), oversight = false) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: group(), oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

function routes(data: Expense = expense(), query = "") {
  return {
    [`GET ${API}/expenses/${EXPENSE_ID}${query}`]: () => Response.json(data),
    [`GET ${API}/expenses/${EXPENSE_ID}/history${query}`]: () => Response.json(HISTORY),
    [`GET ${API}/expenses/${EXPENSE_ID}/comments${query}`]: () => Response.json({ data: [], next_cursor: null }),
    [`GET ${API}/groups/${GROUP_ID}/participants${query ? `${query}&` : "?"}limit=100`]: () => Response.json(PEOPLE),
  };
}

describe("expense view", () => {
  it("shows who paid, each share, the debts and the history", async () => {
    stubFetch(routes());
    render(wrap(<ExpenseView />));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.getByText("By percentage")).toBeTruthy();
    expect(await screen.findByText("Sana owes Arslan")).toBeTruthy();
    expect(screen.getByText("(40%)")).toBeTruthy();
    // The date is the viewer's local one: "2026-12-17" from UTC-11 to UTC+12.
    const day = new Date("2026-12-17T11:00:00Z").toLocaleDateString("en-CA");
    expect(day).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(await screen.findByText(`Edited by Arslan on ${day}: PKR 3,000.00`, { exact: false })).toBeTruthy();
    expect(screen.getByText("(Forgot the tip)")).toBeTruthy();
  });

  it("shows shares and percentages without the API's trailing zeros", async () => {
    stubFetch(
      routes(
        expense({
          split_method: "shares",
          splits: [
            { user_id: "me", share: "2000.00", amount: null, percent: null, shares: "2.0000" },
            { user_id: "u2", share: "1000.00", amount: null, percent: null, shares: "1.0000" },
          ],
        }),
      ),
    );
    render(wrap(<ExpenseView />));
    expect(await screen.findByText("(2 shares)")).toBeTruthy();
    expect(screen.getByText("(1 share)")).toBeTruthy();
    cleanup();

    stubFetch(
      routes(
        expense({
          splits: [
            { user_id: "me", share: "2625.00", amount: null, percent: "87.5000", shares: null },
            { user_id: "u2", share: "375.00", amount: null, percent: "12.5000", shares: null },
          ],
        }),
      ),
    );
    render(wrap(<ExpenseView />));
    expect(await screen.findByText("(12.5%)")).toBeTruthy();
    expect(screen.getByText("(87.5%)")).toBeTruthy();
  });

  it("reverses with the reason and the ETag it was read at", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let reversed = false;
    const calls = stubFetch({
      ...routes(),
      [`GET ${API}/expenses/${EXPENSE_ID}`]: () =>
        Response.json(reversed ? expense({ status: "reversed", revision_no: 3 }) : expense()),
      [`POST ${API}/expenses/${EXPENSE_ID}/reverse`]: (init) => {
        reversed = new Headers(init.headers).get("If-Match") === '"2"';
        return Response.json(expense({ status: "reversed", revision_no: 3 }));
      },
    });
    render(wrap(<ExpenseView />));
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Why reverse it?"), "Paid twice");
    await user.click(screen.getByRole("button", { name: "Reverse expense" }));
    await screen.findByText("(reversed)");
    expect(reversed).toBe(true);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ reason: "Paid twice" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
  });

  it("asks for a reason when only spaces were typed, without calling the API", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const calls = stubFetch(routes());
    render(wrap(<ExpenseView />));
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Why reverse it?"), "   ");
    await user.click(screen.getByRole("button", { name: "Reverse expense" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Give a reason.");
    expect(confirm).not.toHaveBeenCalled();
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it("offers no reversal through oversight, to another member, or once money has moved", async () => {
    stubFetch(routes(expense(), "?oversight=true"));
    render(wrap(<ExpenseView />, workspace({ role: "admin" }), true));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
    cleanup();

    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
    cleanup();

    stubFetch(routes(expense({ has_completed_settlements: true })));
    render(wrap(<ExpenseView />));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
  });

  it("lets an Admin reverse someone else's expense", async () => {
    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "admin" })));
    expect(await screen.findByRole("form", { name: "Reverse expense" })).toBeTruthy();
  });

  it("links to the edit page only for someone who may change the expense", async () => {
    const editHref = `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/${EXPENSE_ID}/edit`;
    stubFetch(routes());
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    const link = await screen.findByRole("link", { name: "Edit expense" });
    expect(link.getAttribute("href")).toBe(editHref);
    cleanup();

    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("link", { name: "Edit expense" })).toBeNull();
    cleanup();

    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "admin" })));
    expect((await screen.findByRole("link", { name: "Edit expense" })).getAttribute("href")).toBe(editHref);
  });

  it("doesn't show an expense of another group under this one", async () => {
    stubFetch(routes(expense({ group_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" })));
    render(wrap(<ExpenseView />));
    expect(await screen.findByText("That expense doesn't exist.")).toBeTruthy();
  });

  it("refuses an id that isn't a UUID without calling the API", async () => {
    expenseId = "../members";
    const calls = stubFetch({});
    render(wrap(<ExpenseView />));
    expect(screen.getByText("That expense doesn't exist.")).toBeTruthy();
    await waitFor(() => expect(calls).toEqual([]));
  });
});
