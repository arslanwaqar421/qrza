// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import type { Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { GroupSettings, GroupShell, GroupView } from "../group-view";

let search = "";
let under = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useParams: () => ({ groupId: GROUP_ID }),
  useSearchParams: () => new URLSearchParams(search),
  usePathname: () => `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}${under}`,
}));

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  search = "";
  under = "";
});

const URL_BASE = `/api/bff/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}`;

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupShell>
        <GroupView />
      </GroupShell>
    </WorkspaceContext.Provider>,
  );
}

function renderSettings(ws: Workspace) {
  under = "/settings";
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupShell>
        <GroupSettings />
      </GroupShell>
    </WorkspaceContext.Provider>,
  );
}

describe("group view", () => {
  it("explains that oversight is off instead of a generic error", async () => {
    search = "view=oversight";
    stubFetch({
      [`GET ${URL_BASE}?oversight=true`]: () =>
        Response.json({ code: "oversight_disabled" }, { status: 403 }),
    });
    renderAs(workspace({ role: "admin" }));
    expect(await screen.findByRole("heading", { name: "Oversight is off" })).toBeTruthy();
    expect(screen.getByText("Only the workspace Owner can turn it on.")).toBeTruthy();
    expect(screen.queryByText("You don't have permission to do that.")).toBeNull();
  });

  it("points the Owner to Settings when oversight is off", async () => {
    search = "view=oversight";
    stubFetch({
      [`GET ${URL_BASE}?oversight=true`]: () =>
        Response.json({ code: "oversight_disabled" }, { status: 403 }),
    });
    renderAs(workspace({ role: "owner" }));
    const link = await screen.findByRole("link", { name: "Turn oversight on in Settings" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/settings`);
  });

  it("shows Expenses, Activity and Report tabs that keep the oversight view", async () => {
    search = "view=oversight";
    stubFetch({ [`GET ${URL_BASE}?oversight=true`]: () => Response.json(group()) });
    renderAs(workspace({ role: "admin", oversight_enabled: true }));
    const activity = await screen.findByRole("link", { name: "Activity" });
    expect(activity.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/activity?view=oversight`);
    expect(screen.getByRole("link", { name: "Expenses" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "Report" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/report?view=oversight`,
    );
    expect(screen.queryByRole("link", { name: "Recurring" })).toBeNull();
  });

  it("shows a guest only what they can open", async () => {
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group({ is_manager: false })) });
    renderAs(workspace({ role: "external" }));
    expect(await screen.findByRole("link", { name: "Activity" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Report" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Recurring" })).toBeNull();
    expect(screen.queryByRole("link", { name: "All groups" })).toBeNull();
  });

  it("shows a participant the Recurring tab", async () => {
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group()) });
    renderAs(workspace({ role: "member" }));
    const tab = await screen.findByRole("link", { name: "Recurring" });
    expect(tab.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/recurring`);
  });

  it("lets a manager rename the group", async () => {
    const calls = stubFetch({
      [`GET ${URL_BASE}`]: () => Response.json(group()),
      [`PATCH ${URL_BASE}`]: () => Response.json(group({ name: "Skardu trip" })),
    });
    renderSettings(workspace({ role: "member" }));
    const name = await screen.findByLabelText("Name");
    const user = userEvent.setup();
    await user.clear(name);
    await user.type(name, "Skardu trip");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("PATCH"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("PATCH"))?.body).toEqual({ name: "Skardu trip" });
  });

  it("lets a manager restore an archived group", async () => {
    let restored = false;
    const calls = stubFetch({
      [`GET ${URL_BASE}`]: () => Response.json(group({ status: restored ? "active" : "archived" })),
      [`POST ${URL_BASE}/restore`]: () => {
        restored = true;
        return Response.json(group());
      },
    });
    renderAs(workspace({ role: "member" }));
    const restore = await screen.findByRole("button", { name: "Restore group" });
    expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
    await userEvent.setup().click(restore);
    await waitFor(() => expect(calls.some((c) => c.key === `POST ${URL_BASE}/restore`)).toBe(true));
    expect(await screen.findByRole("link", { name: "Settings" })).toBeTruthy();
  });

  it("offers no restore to someone who does not manage the group", async () => {
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group({ status: "archived", is_manager: false })) });
    renderAs(workspace({ role: "member" }));
    await screen.findByRole("heading", { name: /Hunza trip/ });
    expect(screen.queryByRole("button", { name: "Restore group" })).toBeNull();
  });

  it("offers a Viewer who created the group neither editing nor restore", async () => {
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group()) });
    renderSettings(workspace({ role: "viewer" }));
    // Not even at the address of the settings page.
    await waitFor(() => expect(screen.queryByRole("status", { name: "Loading" })).toBeNull());
    expect(screen.queryByRole("form", { name: "Group details" })).toBeNull();
    cleanup();
    under = "";
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group({ status: "archived" })) });
    renderAs(workspace({ role: "viewer" }));
    await screen.findByRole("heading", { name: /Hunza trip/ });
    expect(screen.queryByRole("button", { name: "Restore group" })).toBeNull();
  });

  it("offers no restore in an archived workspace", async () => {
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group({ status: "archived" })) });
    renderAs(workspace({ role: "owner", status: "archived" }));
    await screen.findByRole("heading", { name: /Hunza trip/ });
    expect(screen.queryByRole("button", { name: "Restore group" })).toBeNull();
  });

  it("takes the description on one line, as the API refuses line breaks there", async () => {
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group()) });
    renderSettings(workspace({ role: "member" }));
    await screen.findByLabelText("Name");
    expect(screen.getByLabelText("Description").tagName).toBe("INPUT");
  });

  it("reads through oversight read-only for an Admin", async () => {
    search = "view=oversight";
    stubFetch({ [`GET ${URL_BASE}?oversight=true`]: () => Response.json(group({ is_manager: true })) });
    renderAs(workspace({ role: "admin" }));
    expect(await screen.findByText(/viewing this group through oversight/)).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Group details" })).toBeNull();
  });

  it("ignores the oversight flag for a member", async () => {
    search = "view=oversight";
    const calls = stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group({ is_manager: false })) });
    renderAs(workspace({ role: "member" }));
    await screen.findByRole("heading", { name: "Hunza trip" });
    expect(calls[0].key).toBe(`GET ${URL_BASE}`);
  });

  it("lists the group's expenses and links to each one", async () => {
    stubFetch({
      [`GET ${URL_BASE}`]: () => Response.json(group()),
      [`GET ${URL_BASE}/expenses?limit=100`]: () =>
        Response.json({
          data: [
            {
              id: "e1",
              group_id: GROUP_ID,
              status: "reversed",
              title: "Dinner <b>",
              amount: { amount: "12000.00", currency: "PKR" },
              expense_date: "2026-12-17",
              created_by: { id: "me", display_name: "Arslan" },
            },
          ],
          next_cursor: "c1",
        }),
      [`GET ${URL_BASE}/expenses?limit=100&cursor=c1`]: () =>
        Response.json({
          data: [
            {
              id: "e2",
              group_id: GROUP_ID,
              status: "active",
              title: "Fuel",
              amount: { amount: "500.00", currency: "PKR" },
              expense_date: "2026-12-16",
              created_by: { id: "me", display_name: "Arslan" },
            },
          ],
          next_cursor: null,
        }),
    });
    renderAs(workspace());
    const link = await screen.findByRole("link", { name: "Dinner <b>" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/e1`);
    expect(screen.getByText("PKR 12,000.00")).toBeTruthy();
    expect(screen.getByText(/\(reversed\)/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("link", { name: "Fuel" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Dinner <b>" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("keeps oversight on expense links", async () => {
    search = "view=oversight";
    stubFetch({
      [`GET ${URL_BASE}?oversight=true`]: () => Response.json(group()),
      [`GET ${URL_BASE}/expenses?oversight=true&limit=100`]: () =>
        Response.json({
          data: [
            {
              id: "e1",
              group_id: GROUP_ID,
              status: "active",
              title: "Fuel",
              amount: { amount: "500.00", currency: "PKR" },
              expense_date: "2026-12-17",
              created_by: { id: "u2", display_name: null },
            },
          ],
          next_cursor: null,
        }),
    });
    renderAs(workspace({ role: "admin" }));
    const link = await screen.findByRole("link", { name: "Fuel" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/e1?view=oversight`);
    expect(screen.getByText(/^Added by a former member,/)).toBeTruthy();
  });
});
