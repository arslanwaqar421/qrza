// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import type { Dashboard } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import WorkspaceHomePage from "../page";
import { workspaceTabs } from "../tabs";

afterEach(cleanup);

const DASHBOARD = `GET /api/bff/workspaces/${WORKSPACE_ID}/dashboard`;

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

function renderHome() {
  render(
    <WorkspaceContext.Provider value={{ workspace: workspace(), reload: () => {} }}>
      <WorkspaceHomePage />
    </WorkspaceContext.Provider>,
  );
}

describe("workspace home", () => {
  it("shows what the user is owed and owes, and the net", async () => {
    const calls = stubFetch({ [DASHBOARD]: () => Response.json(dashboard()) });
    renderHome();
    const totals = await screen.findByRole("region", { name: "Your totals" });
    expect(within(totals).getByText(/PKR 1,500\.00/)).toBeTruthy();
    expect(within(totals).getByText(/PKR 250\.50/)).toBeTruthy();
    expect(within(totals).getByText("You're owed PKR 1,249.50")).toBeTruthy();
    expect(calls.map((c) => c.key)).toEqual([DASHBOARD]);
    expect(screen.getByText("Nothing has happened in your groups yet.")).toBeTruthy();
    const steps = screen.getByRole("group", { name: "First steps" });
    expect(within(steps).getByRole("link", { name: "Invite people" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/invitations`,
    );
    expect(within(steps).getByRole("link", { name: "Create a group" })).toBeTruthy();
  });

  it("says all square and counts payments waiting on a confirmation", async () => {
    stubFetch({
      [DASHBOARD]: () =>
        Response.json(
          dashboard({
            outstanding: { owed_to_me: "0.00", i_owe: "0.00", net: "0.00" },
            pending_to_confirm: 2,
            pending_awaiting: 1,
          }),
        ),
    });
    renderHome();
    expect(await screen.findByText("All square")).toBeTruthy();
    expect(screen.getByText(/2 payments wait for you to confirm/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Your groups" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/groups`,
    );
    expect(screen.getByText(/1 of your payments waits for the/)).toBeTruthy();
  });

  it("lists recent activity, naming the system and former members", async () => {
    stubFetch({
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
    expect(await screen.findByText("You owe PKR 100.00")).toBeTruthy();
    const activity = screen.getByRole("region", { name: "Recent activity" });
    const items = within(activity).getAllByRole("listitem");
    expect(items[0].textContent).toContain("Added Groceries");
    expect(items[0].textContent).toContain("Sana");
    expect(items[1].textContent).toContain("QRZA");
  });

  it("shows the API's refusal", async () => {
    stubFetch({});
    renderHome();
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});

describe("workspace tabs", () => {
  it("opens on Home and keeps Settings as its own tab", () => {
    const tabs = workspaceTabs(workspace({ role: "member" }));
    expect(tabs[0]).toEqual({ path: "", label: "Home" });
    expect(tabs.at(-1)).toEqual({ path: "/settings", label: "Settings" });
  });
});
