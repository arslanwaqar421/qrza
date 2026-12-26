// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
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
  data: [
    { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u3", display_name: "Bilal", role: "member", status: "left", joined_at: "2026-12-01T00:00:00Z" },
  ],
  next_cursor: null,
};
const CATEGORIES = {
  data: [{ id: "c1", name: "Food", icon: "food", color: "#FF0000", system: true }],
  next_cursor: null,
};
const SAVED = { id: "e9" };

/** The form's default date: today in the person's own time zone. */
const today = () => new Date().toLocaleDateString("en-CA");

function edited(overrides: Partial<Expense> = {}): Expense {
  return {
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
      { user_id: "me", share: "600.00", amount: null, percent: null, shares: "2.0000" },
      { user_id: "u3", share: "300.00", amount: null, percent: null, shares: "1.0000" },
    ],
    ...overrides,
  } as unknown as Expense;
}

function optionLabels(select: HTMLElement): string[] {
  return within(select)
    .getAllByRole("option")
    .map((option) => option.textContent ?? "");
}

function routes(extra: Record<string, (init: RequestInit) => Response> = {}) {
  return stubFetch({
    [`GET ${API}/groups/${GROUP_ID}/participants?limit=100`]: () => Response.json(PEOPLE),
    [`GET ${API}/categories?limit=100`]: () => Response.json(CATEGORIES),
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
  await user.type(await screen.findByLabelText("What was it for?"), "Dinner");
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
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({
      title: "Dinner",
      description: null,
      category_id: "c1",
      expense_date: today(),
      amount: { amount: "3000", currency: "PKR" },
      payers: [{ user_id: "me", amount: "3000" }],
      split: { method: "equal", participants: [{ user_id: "me" }, { user_id: "u2" }] },
    });
  });

  it("hands the expense back instead of opening its page when it was added in a dialog", async () => {
    push.mockClear();
    routes();
    const onAdded = vi.fn();
    render(wrap(<ExpenseForm userId="me" onAdded={onAdded} />));
    const user = userEvent.setup();
    await fillBasics(user);
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    await waitFor(() => expect(onAdded).toHaveBeenCalledWith(SAVED));
    expect(push).not.toHaveBeenCalled();
  });

  it("folds the options most people leave alone, and unfolds them for a field the browser refuses", async () => {
    const calls = routes();
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    await fillBasics(user);
    const more = document.querySelector("details")!;
    expect(more.open).toBe(false);
    expect(more.querySelector("summary")?.textContent).toMatch(/2 people.*More\s+options/);
    await user.clear(screen.getByLabelText("Date"));
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    expect(more.open).toBe(true);
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it("takes no decimals in a JPY amount", async () => {
    routes();
    render(
      <WorkspaceContext.Provider value={{ workspace: workspace({ base_currency: "JPY" }), reload: vi.fn() }}>
        <GroupContext.Provider value={{ group: group(), oversight: false, readQuery: "", reload: vi.fn() }}>
          <ExpenseForm userId="me" />
        </GroupContext.Provider>
      </WorkspaceContext.Provider>,
    );
    const amount = (await screen.findByLabelText("Amount (JPY)")) as HTMLInputElement;
    const user = userEvent.setup();
    await user.type(amount, "1200.50");
    expect(amount.validity.patternMismatch).toBe(true);
    await user.clear(amount);
    await user.type(amount, "1200");
    expect(amount.validity.patternMismatch).toBe(false);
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
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({
      title: "Dinner",
      description: null,
      category_id: "c1",
      expense_date: today(),
      amount: { amount: "3000", currency: "PKR" },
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

  it("doesn't offer a payer someone already chosen in another row", async () => {
    routes();
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    expect(optionLabels(await screen.findByLabelText("Payer 1"))).toEqual(["Arslan", "Sana"]);
    await user.click(screen.getByRole("button", { name: "Add another payer" }));
    expect(optionLabels(screen.getByLabelText("Payer 1"))).toEqual(["Arslan"]);
    expect(optionLabels(screen.getByLabelText("Payer 2"))).toEqual(["Sana"]);
    expect((screen.getByLabelText("Payer 2") as HTMLSelectElement).value).toBe("u2");
    await user.click(screen.getAllByRole("button", { name: "Remove" })[1]);
    expect(optionLabels(screen.getByLabelText("Payer 1"))).toEqual(["Arslan", "Sana"]);
  });

  it("empties itself after adding, so the next visit starts fresh", async () => {
    routes();
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    await fillBasics(user);
    await user.click(screen.getByRole("button", { name: "Add another payer" }));
    await user.type(screen.getByLabelText("Payer 1 paid"), "2000");
    await user.type(screen.getByLabelText("Payer 2 paid"), "1000");
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect((screen.getByLabelText("What was it for?") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("Amount (PKR)") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("Category") as HTMLSelectElement).value).toBe("");
    expect(screen.queryByLabelText("Payer 2")).toBeNull();
    expect((screen.getByRole("button", { name: "Add expense" }) as HTMLButtonElement).disabled).toBe(false);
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
    expect((screen.getByLabelText("What was it for?") as HTMLInputElement).value).toBe("Dinner");
    expect((screen.getByRole("button", { name: "Add expense" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("edits with the ETag it was read at and leaves out someone who left", async () => {
    let ifMatch: string | null = null;
    const calls = routes({
      [`PUT ${API}/expenses/e1`]: (init) => {
        ifMatch = new Headers(init.headers).get("If-Match");
        return Response.json({ id: "e1" });
      },
    });
    render(wrap(<ExpenseForm userId="me" expense={edited()} />));
    expect(await screen.findByText(/Bilal left the group/)).toBeTruthy();
    // The API's "2.0000" is filled in as "2".
    expect((screen.getByLabelText("Shares for Arslan") as HTMLInputElement).value).toBe("2");
    expect((screen.getByRole("checkbox", { name: "Sana" }) as HTMLInputElement).checked).toBe(false);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Why the change? (optional)"), "Bilal left");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(ifMatch).toBe('"4"');
    expect(calls.find((c) => c.key.startsWith("PUT"))?.body).toEqual({
      title: "Fuel",
      description: "Return trip",
      category_id: "c1",
      expense_date: "2026-12-10",
      amount: { amount: "900.00", currency: "PKR" },
      payers: [{ user_id: "me", amount: "900.00" }],
      split: { method: "shares", participants: [{ user_id: "me", shares: "2" }] },
      reason: "Bilal left",
    });
  });

  it("sends If-Match for the revision it was filled from, not a newer prop", async () => {
    let ifMatch: string | null = null;
    const calls = routes({
      [`PUT ${API}/expenses/e1`]: (init) => {
        ifMatch = new Headers(init.headers).get("If-Match");
        return Response.json({ id: "e1" });
      },
    });
    const { rerender } = render(wrap(<ExpenseForm userId="me" expense={edited()} />));
    await screen.findByLabelText("Shares for Arslan");
    // Without a new key the form keeps the values it shows, so it must keep their revision too.
    rerender(wrap(<ExpenseForm userId="me" expense={edited({ revision_no: 5, title: "Fuel and tolls" })} />));
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(ifMatch).toBe('"4"');
    expect(calls.find((c) => c.key.startsWith("PUT"))?.body).toMatchObject({ title: "Fuel" });
  });

  it("keeps a category that is no longer in the list instead of switching it", async () => {
    const calls = routes({ [`PUT ${API}/expenses/e1`]: () => Response.json({ id: "e1" }) });
    render(wrap(<ExpenseForm userId="me" expense={edited({ category: { id: "c-old", name: null } })} />));
    const select = (await screen.findByLabelText("Category")) as HTMLSelectElement;
    expect(select.value).toBe("c-old");
    expect(optionLabels(select)).toEqual(["Choose a category", "Removed category", "Food"]);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(calls.find((c) => c.key.startsWith("PUT"))?.body).toMatchObject({ category_id: "c-old" });
    cleanup();

    routes();
    render(wrap(<ExpenseForm userId="me" expense={edited({ category: { id: "c-trip", name: "Travel" } })} />));
    const named = (await screen.findByLabelText("Category")) as HTMLSelectElement;
    expect(named.value).toBe("c-trip");
    expect(optionLabels(named)).toEqual(["Choose a category", "Travel", "Food"]);
  });

  it("schedules a one-off expense on the chosen date", async () => {
    const calls = routes({ [`POST ${API}/groups/${GROUP_ID}/recurring-expenses`]: () => Response.json({ id: "r1" }) });
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    await fillBasics(user);
    await user.selectOptions(screen.getByLabelText("Repeat"), "once");
    expect(screen.queryByLabelText("Every")).toBeNull();
    expect(screen.queryByLabelText("Ends on (optional)")).toBeNull();
    expect(screen.getByLabelText("Date to add it")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/recurring`),
    );
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({
      template: {
        title: "Dinner",
        description: null,
        category_id: "c1",
        amount: { amount: "3000", currency: "PKR" },
        payers: [{ user_id: "me", amount: "3000" }],
        split: { method: "equal", participants: [{ user_id: "me" }, { user_id: "u2" }] },
      },
      rule: "once",
      interval: 1,
      start_date: today(),
      end_date: null,
    });
  });

  it("adds a repeating expense and then starts fresh", async () => {
    const calls = routes({ [`POST ${API}/groups/${GROUP_ID}/recurring-expenses`]: () => Response.json({ id: "r1" }) });
    render(wrap(<ExpenseForm userId="me" />));
    const user = userEvent.setup();
    await fillBasics(user);
    await user.selectOptions(screen.getByLabelText("Repeat"), "weekly");
    await user.clear(screen.getByLabelText("Every"));
    await user.type(screen.getByLabelText("Every"), "2");
    await user.type(screen.getByLabelText("Ends on (optional)"), "2027-06-01");
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toMatchObject({
      rule: "weekly",
      interval: 2,
      start_date: today(),
      end_date: "2027-06-01",
    });
    expect((screen.getByLabelText("Repeat") as HTMLSelectElement).value).toBe("");
    expect((screen.getByLabelText("What was it for?") as HTMLInputElement).value).toBe("");
    expect(screen.queryByLabelText("Every")).toBeNull();
  });

  it("shows no Repeat field when editing an expense", async () => {
    routes();
    render(wrap(<ExpenseForm userId="me" expense={edited()} />));
    await screen.findByLabelText("What was it for?");
    expect(screen.queryByLabelText("Repeat")).toBeNull();
  });
});
