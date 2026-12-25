// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity, type ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Expense, Group, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { EditExpense } from "../[expenseId]/edit/edit-expense";
import { NewExpense } from "../new/new-expense";

const EXPENSE_ID = "3b8f2c4d-5e6a-4b7c-8d9e-0f1a2b3c4d5e";
vi.mock("next/navigation", () => ({
  useParams: () => ({ expenseId: EXPENSE_ID }),
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(cleanup);

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const PEOPLE = {
  data: [
    { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  ],
  next_cursor: null,
};
const CATEGORIES = {
  data: [{ id: "c1", name: "Food", icon: "food", color: "#FF0000", system: true }],
  next_cursor: null,
};

function expense(overrides: Partial<Expense> = {}): Expense {
  return {
    id: EXPENSE_ID,
    group_id: GROUP_ID,
    status: "active",
    title: "Dinner",
    description: null,
    amount: { amount: "3000.00", currency: "PKR" },
    category: { id: "c1", name: "Food" },
    expense_date: "2026-12-17",
    split_method: "equal",
    revision_no: 2,
    created_by: { id: "me", display_name: "Arslan" },
    payers: [{ user_id: "me", amount: "3000.00" }],
    splits: [
      { user_id: "me", share: "1500.00", amount: null, percent: null, shares: null },
      { user_id: "u2", share: "1500.00", amount: null, percent: null, shares: null },
    ],
    debts: [],
    has_completed_settlements: false,
    attachments: [],
    ...overrides,
  } as unknown as Expense;
}

function routes(data: Expense = expense()) {
  return stubFetch({
    [`GET ${API}/expenses/${EXPENSE_ID}`]: () => Response.json(data),
    [`GET ${API}/groups/${GROUP_ID}/participants?limit=100`]: () => Response.json(PEOPLE),
    [`GET ${API}/categories?limit=100`]: () => Response.json(CATEGORIES),
  });
}

function wrap(
  children: ReactNode,
  { ws = workspace(), oversight = false, grp = group() }: { ws?: Workspace; oversight?: boolean; grp?: Group } = {},
) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider
        value={{ group: grp, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}
      >
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

describe("edit expense page", () => {
  it("lets the Member who added it edit it", async () => {
    routes();
    render(wrap(<EditExpense />, { ws: workspace({ role: "member" }) }));
    expect(await screen.findByRole("form", { name: "Edit expense" })).toBeTruthy();
    expect((screen.getByLabelText("What was it for?") as HTMLInputElement).value).toBe("Dinner");
  });

  it("drops an edit left unsaved when the page is visited again", async () => {
    routes();
    const page = (mode: "visible" | "hidden") =>
      wrap(
        <Activity mode={mode}>
          <EditExpense />
        </Activity>,
        { ws: workspace({ role: "member" }) },
      );
    const { rerender } = render(page("visible"));
    await screen.findByRole("form", { name: "Edit expense" });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("What was it for?"), " (draft)");
    expect((screen.getByLabelText("What was it for?") as HTMLInputElement).value).toBe("Dinner (draft)");
    rerender(page("hidden"));
    rerender(page("visible"));
    await vi.waitFor(() => expect((screen.getByLabelText("What was it for?") as HTMLInputElement).value).toBe("Dinner"));
  });

  it("lets an Admin edit someone else's expense", async () => {
    routes(expense({ created_by: { id: "u2", display_name: "Sana" } }));
    render(wrap(<EditExpense />, { ws: workspace({ role: "admin" }) }));
    expect(await screen.findByRole("form", { name: "Edit expense" })).toBeTruthy();
  });

  it("refuses a Viewer without reading the expense", async () => {
    const calls = routes();
    render(wrap(<EditExpense />, { ws: workspace({ role: "viewer" }) }));
    expect(screen.getByText("You can't change expenses in this group.")).toBeTruthy();
    expect(calls).toEqual([]);
  });

  it("refuses through oversight", () => {
    const calls = routes();
    render(wrap(<EditExpense />, { oversight: true }));
    expect(screen.getByText("You can't change expenses in this group.")).toBeTruthy();
    expect(calls).toEqual([]);
  });

  it("refuses a Member who didn't add it", async () => {
    routes(expense({ created_by: { id: "u2", display_name: "Sana" } }));
    render(wrap(<EditExpense />, { ws: workspace({ role: "member" }) }));
    expect(await screen.findByText("You can't change this expense.")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Edit expense" })).toBeNull();
  });

  it("refuses once money has been settled against it, even for the Owner", async () => {
    routes(expense({ has_completed_settlements: true }));
    render(wrap(<EditExpense />));
    expect(await screen.findByText("You can't change this expense.")).toBeTruthy();
  });

  it("refuses a reversed expense", async () => {
    routes(expense({ status: "reversed" }));
    render(wrap(<EditExpense />));
    expect(await screen.findByText("You can't change this expense.")).toBeTruthy();
  });
});

describe("new expense page", () => {
  it("shows the form to a Member", async () => {
    routes();
    render(wrap(<NewExpense />, { ws: workspace({ role: "member" }) }));
    expect(await screen.findByRole("form", { name: "Add expense" })).toBeTruthy();
  });

  it("refuses a Viewer, oversight and an archived group", () => {
    routes();
    render(wrap(<NewExpense />, { ws: workspace({ role: "viewer" }) }));
    expect(screen.getByText("You can't add expenses to this group.")).toBeTruthy();
    cleanup();

    render(wrap(<NewExpense />, { oversight: true }));
    expect(screen.getByText("You can't add expenses to this group.")).toBeTruthy();
    cleanup();

    render(wrap(<NewExpense />, { grp: group({ status: "archived" }) }));
    expect(screen.getByText("You can't add expenses to this group.")).toBeTruthy();
  });
});
