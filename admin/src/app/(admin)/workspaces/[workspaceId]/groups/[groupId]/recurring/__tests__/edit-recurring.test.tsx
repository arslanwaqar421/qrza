// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { RecurringExpense } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { EditRecurring } from "../[recurringId]/edit/edit-recurring";

const ID = "3b8f2c4d-5e6a-4b7c-8d9e-0f1a2b3c4d5e";
const push = vi.fn();
let recurringId = ID;
vi.mock("next/navigation", () => ({
  useParams: () => ({ recurringId }),
  useRouter: () => ({ push }),
}));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  push.mockReset();
  recurringId = ID;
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

function item(overrides: Partial<RecurringExpense> = {}): RecurringExpense {
  return {
    id: ID,
    group_id: GROUP_ID,
    created_by: "me",
    template: {
      title: "Rent",
      description: "Flat",
      category_id: "c-old",
      amount: { amount: "900", currency: "PKR" },
      payers: [{ user_id: "me", amount: "900" }],
      split: {
        method: "shares",
        participants: [
          { user_id: "me", amount: null, percent: null, shares: "2" },
          { user_id: "u3", amount: null, percent: null, shares: "1" },
        ],
      },
    },
    rule: "weekly",
    interval: 2,
    start_date: "2027-01-01",
    end_date: "2027-06-01",
    next_occurrence: "2027-01-01",
    status: "active",
    skipped_dates: [],
    failure_count: 0,
    last_error_code: null,
    version: 7,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    ...overrides,
  };
}

function routes(data = item(), extra: Record<string, (init: RequestInit) => Response> = {}) {
  return stubFetch({
    [`GET ${API}/recurring-expenses/${ID}`]: () => Response.json(data),
    [`GET ${API}/groups/${GROUP_ID}/participants?limit=100`]: () => Response.json(PEOPLE),
    [`GET ${API}/categories?limit=100`]: () => Response.json(CATEGORIES),
    ...extra,
  });
}

function show(role: "owner" | "member" = "member") {
  render(
    <WorkspaceContext.Provider value={{ workspace: workspace({ role }), reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: group(), oversight: false, readQuery: "", reload: vi.fn() }}>
        <EditRecurring />
      </GroupContext.Provider>
    </WorkspaceContext.Provider>,
  );
}

const value = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;

describe("edit recurring expense page", () => {
  it("fills the form from the template and patches it with its version", async () => {
    let ifMatch: string | null = null;
    const calls = routes(item(), {
      [`PATCH ${API}/recurring-expenses/${ID}`]: (init) => {
        ifMatch = new Headers(init.headers).get("If-Match");
        return Response.json(item({ version: 8 }));
      },
    });
    show();
    expect(await screen.findByRole("form", { name: "Edit recurring expense" })).toBeTruthy();
    expect(value("What was it for?")).toBe("Rent");
    expect(value("Amount (PKR)")).toBe("900");
    expect(value("Category")).toBe("c-old");
    expect(value("Notes")).toBe("Flat");
    expect(value("Repeat")).toBe("weekly");
    expect(value("First date")).toBe("2027-01-01");
    expect(value("Every")).toBe("2");
    expect(value("Ends on (optional)")).toBe("2027-06-01");
    expect(value("Payer 1")).toBe("me");
    expect(value("Shares for Arslan")).toBe("2");
    expect(screen.queryByRole("option", { name: "Doesn't repeat" })).toBeNull();
    expect(screen.queryByLabelText("Why the change? (optional)")).toBeNull();
    expect(screen.getByText(/Only future expenses change/)).toBeTruthy();
    expect(screen.getByText(/Bilal left the group/)).toBeTruthy();

    const user = userEvent.setup();
    await user.clear(screen.getByLabelText("Ends on (optional)"));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/recurring`),
    );
    expect(ifMatch).toBe('"7"');
    expect(calls.find((c) => c.key.startsWith("PATCH"))?.body).toEqual({
      template: {
        title: "Rent",
        description: "Flat",
        category_id: "c-old",
        amount: { amount: "900", currency: "PKR" },
        payers: [{ user_id: "me", amount: "900" }],
        split: { method: "shares", participants: [{ user_id: "me", shares: "2" }] },
      },
      rule: "weekly",
      interval: 2,
      start_date: "2027-01-01",
      end_date: null,
    });
  });

  it("keeps the typed values on a version conflict, without retrying", async () => {
    const calls = routes(item(), {
      [`PATCH ${API}/recurring-expenses/${ID}`]: () =>
        Response.json({ code: "version_conflict", detail: "it changed" }, { status: 412 }),
    });
    show();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("What was it for?"), " 2027");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Someone changed this");
    expect(value("What was it for?")).toBe("Rent 2027");
    expect(push).not.toHaveBeenCalled();
    expect(calls.filter((c) => c.key.startsWith("PATCH"))).toHaveLength(1);
  });

  it("is only for the creator", async () => {
    routes(item({ created_by: "u2" }));
    show("owner");
    expect(await screen.findByText("You can't change this recurring expense.")).toBeTruthy();
    expect(screen.queryByRole("form")).toBeNull();
  });

  it("treats another group's template, or a malformed id, as missing", async () => {
    routes(item({ group_id: "other" }));
    show();
    expect(await screen.findByText("That recurring expense doesn't exist.")).toBeTruthy();
    cleanup();
    recurringId = "../x";
    const calls = routes();
    show();
    expect(screen.getByText("That recurring expense doesn't exist.")).toBeTruthy();
    expect(calls).toEqual([]);
  });
});
