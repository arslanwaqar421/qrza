// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Expense } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { ExpenseForm } from "../expense-form";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

afterEach(() => {
  cleanup();
  push.mockReset();
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const PEOPLE = {
  items: [
    { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u3", display_name: "Bilal", role: "member", status: "left", joined_at: "2026-12-01T00:00:00Z" },
  ],
  next_offset: null,
};
const CATEGORIES = {
  items: [{ id: "c1", name: "Food", icon: "food", color: "#FF0000", system: true }],
  next_offset: null,
};
const SAVED = { id: "e9" };

function routes(extra: Record<string, (init: RequestInit) => Response> = {}) {
  return stubFetch({
    [`GET ${API}/groups/${GROUP_ID}/participants?limit=200`]: () => Response.json(PEOPLE),
    [`GET ${API}/categories?limit=200`]: () => Response.json(CATEGORIES),
    [`POST ${API}/groups/${GROUP_ID}/expenses`]: () => Response.json(SAVED, { status: 201 }),
    ...extra,
  });
}

function wrap(children: ReactNode) {
  return (
    <WorkspaceContext.Provider value={{ workspace: workspace(), reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: group(), oversight: false, readQuery: "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

async function fillBasics(user: ReturnType<typeof userEvent.setup>, amount = "3000") {
  await user.type(await screen.findByLabelText("Title"), "Dinner");
  await user.type(screen.getByLabelText("Amount (PKR)"), amount);
  await user.selectOptions(screen.getByLabelText("Category"), "c1");
}

describe("expense form", () => {
  it("adds an expense paid by me and split equally between active participants", async () => {
    const calls = routes();
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    await fillBasics(user);
    expect(screen.queryByLabelText("Bilal")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/e9`),
    );
    const body = calls.find((c) => c.key.startsWith("POST"))?.body as Record<string, unknown>;
    expect(body).toMatchObject({
      title: "Dinner",
      description: null,
      category_id: "c1",
      amount: { amount: "3000", currency: "PKR" },
      payers: [{ user_id: "me", amount: "3000" }],
      split: { method: "equal", participants: [{ user_id: "me" }, { user_id: "u2" }] },
    });
    expect(body).not.toHaveProperty("reason");
  });

  it("sends each person's percentage and each payer's amount", async () => {
    const calls = routes();
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    await fillBasics(user);
    await user.click(screen.getByRole("button", { name: "Add another payer" }));
    await user.type(screen.getByLabelText("Payer 1 paid"), "2000");
    await user.type(screen.getByLabelText("Payer 2 paid"), "1000");
    await user.selectOptions(screen.getByLabelText("Split"), "percentage");
    await user.type(screen.getByLabelText("Percent for Arslan"), "60");
    await user.type(screen.getByLabelText("Percent for Sana"), "40");
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toMatchObject({
      payers: [
        { user_id: "me", amount: "2000" },
        { user_id: "u2", amount: "1000" },
      ],
      split: {
        method: "percentage",
        participants: [
          { user_id: "me", percent: "60" },
          { user_id: "u2", percent: "40" },
        ],
      },
    });
  });

  it("shows the API's refusal and stays on the form", async () => {
    routes({
      [`POST ${API}/groups/${GROUP_ID}/expenses`]: () =>
        Response.json({ code: "invalid_expense", detail: "the payers must add up to the amount" }, { status: 422 }),
    });
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    await fillBasics(user);
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    expect((await screen.findByRole("alert")).textContent).toBe("the payers must add up to the amount");
    expect(push).not.toHaveBeenCalled();
  });

  it("edits with the ETag it was read at and leaves out someone who left", async () => {
    const expense = {
      id: "e1",
      group_id: GROUP_ID,
      status: "active",
      title: "Fuel",
      description: "Return trip",
      amount: { amount: "900.00", currency: "PKR" },
      category: { id: "c1", name: "Food" },
      expense_date: "2026-12-10",
      split_method: "shares",
      revision_no: 4,
      created_by: { id: "me", display_name: "Arslan" },
      payers: [{ user_id: "me", amount: "900.00" }],
      splits: [
        { user_id: "me", share: "600.00", amount: null, percent: null, shares: "2" },
        { user_id: "u3", share: "300.00", amount: null, percent: null, shares: "1" },
      ],
    } as unknown as Expense;
    let ifMatch: string | null = null;
    const calls = routes({
      [`PUT ${API}/expenses/e1`]: (init) => {
        ifMatch = new Headers(init.headers).get("If-Match");
        return Response.json({ id: "e1" });
      },
    });
    render(wrap(<ExpenseForm userId="me" expense={expense} />));
    expect(await screen.findByText(/Bilal left the group/)).toBeTruthy();
    expect((screen.getByLabelText("Shares for Arslan") as HTMLInputElement).value).toBe("2");
    expect((screen.getByRole("checkbox", { name: "Sana" }) as HTMLInputElement).checked).toBe(false);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Why the change? (optional)"), "Bilal left");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(ifMatch).toBe('"4"');
    const put = calls.find((c) => c.key.startsWith("PUT"));
    expect(put?.body).toMatchObject({
      title: "Fuel",
      description: "Return trip",
      expense_date: "2026-12-10",
      reason: "Bilal left",
      split: { method: "shares", participants: [{ user_id: "me", shares: "2" }] },
    });
  });
});
