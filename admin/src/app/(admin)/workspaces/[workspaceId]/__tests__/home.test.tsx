// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { dialogs } from "@/lib/client/dialogs";
import type { Dashboard, Settlement, Workspace } from "@/lib/client/types";
import { WaitingProvider } from "@/lib/client/waiting";
import { WorkspaceContext } from "@/lib/client/workspace";

import WorkspaceHomePage from "../page";
import { workspaceTabs } from "../tabs";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));
vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

afterEach(cleanup);

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const DASHBOARD = `GET ${API}/dashboard`;
const WAITING = `GET ${API}/settlements?status=pending&role=recipient&limit=100`;

function dashboard(overrides: Partial<Dashboard> = {}): Dashboard {
  return {
    currency: "PKR",
    outstanding: { owed_to_me: "1500.00", i_owe: "250.50", net: "1249.50" },
    pending_to_confirm: 0,
    pending_awaiting: 0,
    recent_activity: [],
    ...overrides,
  };
}

function payment(overrides: Partial<Settlement> = {}): Settlement {
  return {
    id: "s1",
    group_id: GROUP_ID,
    debt_id: "d1",
    expense_id: "e1",
    payer: { id: "u2", display_name: "Sana" },
    recipient: { id: "me", display_name: "Arslan" },
    recorded_by: "u2",
    amount: { amount: "500.00", currency: "PKR" },
    method: "easypaisa",
    note: null,
    status: "pending",
    policy_applied: "recipient_confirmation",
    created_at: "2026-12-18T10:00:00Z",
    completed_at: null,
    responded_at: null,
    response_note: null,
    ...overrides,
  };
}

const nothingWaits = { [WAITING]: () => Response.json({ data: [], next_cursor: null }) };

/** As a Member, who isn't shown the workspace's spending, unless another role is given. */
function renderHome(overrides: Partial<Workspace> = { role: "member" }) {
  render(
    <WorkspaceContext.Provider value={{ workspace: workspace(overrides), reload: () => {} }}>
      <WaitingProvider>
        <WorkspaceHomePage />
      </WaitingProvider>
    </WorkspaceContext.Provider>,
  );
}

describe("workspace home", () => {
  it("shows what the user is owed and owes, and the net", async () => {
    const calls = stubFetch({ ...nothingWaits, [DASHBOARD]: () => Response.json(dashboard()) });
    renderHome();
    const totals = await screen.findByRole("region", { name: "Your totals" });
    expect(totals.textContent).toContain("Overall, you get back");
    expect(totals.querySelector(".hero")?.textContent).toBe("PKR 1,249.50");
    expect(totals.querySelector(".owed")?.textContent).toBe("PKR 1,500");
    expect(totals.querySelector(".owe")?.textContent).toBe("PKR 250.50");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Salaam, Arslan");
    expect(screen.getByText("Nothing has happened in your groups yet.")).toBeTruthy();
    expect(await screen.findByText(/^All done/)).toBeTruthy();
    // A Member's page asks for nothing about the whole workspace.
    expect(calls.map((c) => c.key).sort()).toEqual([DASHBOARD, WAITING].sort());
  });

  it("offers an Owner the first steps in a quiet workspace", async () => {
    stubFetch({ ...nothingWaits, [DASHBOARD]: () => Response.json(dashboard()) });
    renderHome({ role: "owner" });
    const steps = await screen.findByRole("group", { name: "First steps" });
    expect(within(steps).getByRole("link", { name: "Invite people" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/invitations`,
    );
    expect(within(steps).getByRole("link", { name: "Create a group" })).toBeTruthy();
  });

  it("shows an Admin the spending of the last six months", async () => {
    vi.useFakeTimers({ now: new Date(2026, 11, 20), toFake: ["Date"] });
    stubFetch({
      ...nothingWaits,
      [DASHBOARD]: () => Response.json(dashboard()),
      [`GET ${API}/reports/workspace?from=2026-07-01`]: () =>
        Response.json({
          currency: "PKR",
          from: "2026-07-01",
          to: "2026-12-20",
          totals: { expense_count: 2, amount: "900.00" },
          by_month: [
            { month: "2026-10", expense_count: 1, amount: "300.00" },
            { month: "2026-12", expense_count: 1, amount: "600.00" },
          ],
          by_category: [],
          open_balances: "0.00",
        }),
    });
    renderHome({ role: "admin" });
    const chart = await screen.findByRole("list", { name: "Spending by month" });
    const bars = within(chart).getAllByRole("listitem");
    expect(bars).toHaveLength(6);
    expect(bars[0].textContent).toContain("Jul 2026: PKR 0");
    expect(bars[5].textContent).toContain("Dec 2026: PKR 600");
    vi.useRealTimers();
  });

  it("says all square and counts the user's payments that wait on someone else", async () => {
    stubFetch({
      ...nothingWaits,
      [DASHBOARD]: () =>
        Response.json(
          dashboard({ outstanding: { owed_to_me: "0.00", i_owe: "0.00", net: "0.00" }, pending_awaiting: 1 }),
        ),
    });
    renderHome();
    expect(await screen.findByText("You're all square")).toBeTruthy();
    expect(screen.getByText(/1 of your payments waits for the/)).toBeTruthy();
  });

  it("confirms a payment, then reads the totals and what waits again", async () => {
    let answered = false;
    const toast = vi.spyOn(dialogs, "toast").mockImplementation(() => {});
    const calls = stubFetch({
      [DASHBOARD]: () => Response.json(dashboard()),
      [WAITING]: () => Response.json({ data: answered ? [] : [payment()], next_cursor: null }),
      [`GET ${API}/groups?limit=100`]: () =>
        Response.json({ data: [{ id: GROUP_ID, name: "Hunza trip" }], next_cursor: null }),
      [`POST ${API}/settlements/s1/confirm`]: () => {
        answered = true;
        return Response.json(payment({ status: "completed" }));
      },
    });
    renderHome();
    const ask = await screen.findByRole("group", { name: "Payment from Sana" });
    expect(ask.textContent).toContain("Sana paid you PKR 500.00");
    await waitFor(() => expect(ask.textContent).toContain("in Hunza trip"));
    await userEvent.setup().click(within(ask).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText(/^All done/)).toBeTruthy();
    expect(toast).toHaveBeenCalledWith("Payment confirmed");
    expect(calls.filter((c) => c.key === DASHBOARD)).toHaveLength(2);
  });

  it("shows a payment made for several bills once, and confirms all of it", async () => {
    vi.spyOn(dialogs, "toast").mockImplementation(() => {});
    const calls = stubFetch({
      [DASHBOARD]: () => Response.json(dashboard()),
      [WAITING]: () =>
        Response.json({
          data: [
            payment(),
            payment({ id: "s2", amount: { amount: "20.50", currency: "PKR" } }),
            payment({ id: "s3", created_at: "2026-12-19T10:00:00Z" }),
          ],
          next_cursor: null,
        }),
      [`POST ${API}/settlements/batch/confirm`]: () => Response.json({ data: [] }),
    });
    renderHome();
    const [both, alone] = await screen.findAllByRole("group", { name: "Payment from Sana" });
    expect(both.textContent).toContain("Sana paid you PKR 520.50");
    expect(both.textContent).toContain("for 2 bills");
    expect(alone.textContent).toContain("Sana paid you PKR 500.00");
    await userEvent.setup().click(within(both).getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ settlement_ids: ["s1", "s2"] }),
    );
  });

  it("says a payment never came, with why, and shows a refusal", async () => {
    const prompt = vi.spyOn(dialogs, "prompt").mockResolvedValueOnce(null).mockResolvedValueOnce("Not in my account");
    const calls = stubFetch({
      [DASHBOARD]: () => Response.json(dashboard()),
      [WAITING]: () => Response.json({ data: [payment()], next_cursor: null }),
      [`POST ${API}/settlements/s1/reject`]: () => Response.json({ code: "settlement_not_pending" }, { status: 409 }),
    });
    renderHome();
    const user = userEvent.setup();
    const button = await screen.findByRole("button", { name: "Not received" });
    await user.click(button);
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
    await user.click(button);
    expect(prompt).toHaveBeenCalledTimes(2);
    expect(await screen.findByText("This payment has already been answered or cancelled.")).toBeTruthy();
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ note: "Not in my account" });
  });

  it("lists recent activity, naming the system and former members", async () => {
    stubFetch({
      ...nothingWaits,
      [DASHBOARD]: () =>
        Response.json(
          dashboard({
            outstanding: { owed_to_me: "0.00", i_owe: "100.00", net: "-100.00" },
            recent_activity: [
              {
                id: "a1",
                actor: { id: "u2", display_name: "Sana" },
                action: "expense.created",
                entity_type: "expense",
                entity_id: null,
                summary: "Added Groceries",
                created_at: "2026-12-20T10:00:00Z",
              },
              {
                id: "a2",
                actor: null,
                action: "debt.written_off",
                entity_type: "debt",
                entity_id: null,
                summary: "Wrote off a debt",
                created_at: "2026-12-19T10:00:00Z",
              },
            ],
          }),
        ),
    });
    renderHome();
    expect(await screen.findByText("Overall, you owe")).toBeTruthy();
    const activity = screen.getByRole("region", { name: "Recent activity" });
    const items = within(activity).getAllByRole("listitem");
    expect(items[0].textContent).toContain("Added Groceries");
    expect(items[0].textContent).toContain("Sana");
    expect(items[1].textContent).toContain("QRZA");
  });

  it("shows the API's refusal", async () => {
    stubFetch({ ...nothingWaits });
    renderHome();
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});

describe("workspace tabs", () => {
  it("opens on Home and keeps Settings as its own tab", () => {
    const tabs = workspaceTabs(workspace({ role: "member" }));
    expect(tabs[0]).toMatchObject({ path: "", label: "Home" });
    expect(tabs.at(-1)).toMatchObject({ path: "/settings", label: "Settings" });
  });
});
