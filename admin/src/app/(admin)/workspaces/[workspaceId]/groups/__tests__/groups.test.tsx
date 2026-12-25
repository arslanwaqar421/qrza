// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group } from "@/lib/client/__tests__/group-fixture";
import type { Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import GroupsPage from "../page";

afterEach(cleanup);

const GROUP = group();

const LIST = `GET /api/bff/workspaces/${WORKSPACE_ID}/groups?limit=100`;

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupsPage />
    </WorkspaceContext.Provider>,
  );
}

describe("groups page", () => {
  it("shows more groups a page at a time", async () => {
    stubFetch({
      [LIST]: () => Response.json({ data: [GROUP], next_cursor: "c1" }),
      [`${LIST}&cursor=c1`]: () => Response.json({ data: [{ ...GROUP, id: "g2", name: "Office lunch" }], next_cursor: null }),
    });
    renderAs(workspace());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("link", { name: "Office lunch" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("lists my groups and lets an Admin switch to every group", async () => {
    stubFetch({
      [LIST]: () => Response.json({ data: [GROUP], next_cursor: null }),
      [`${LIST}&oversight=true`]: () =>
        Response.json({ data: [GROUP, { ...GROUP, id: "g2", name: "Office lunch", is_manager: false }], next_cursor: null }),
    });
    renderAs(workspace({ role: "admin", oversight_enabled: true }));
    await screen.findByText("Hunza trip");
    expect(screen.queryByText("Office lunch")).toBeNull();
    await userEvent.setup().click(screen.getByLabelText(/Show every group/));
    const link = await screen.findByRole("link", { name: "Office lunch" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/g2?view=oversight`);
  });

  it("tells an Admin that oversight is off instead of offering it", async () => {
    const calls = stubFetch({ [LIST]: () => Response.json({ data: [GROUP], next_cursor: null }) });
    renderAs(workspace({ role: "admin", oversight_enabled: false }));
    await screen.findByText("Hunza trip");
    expect(screen.queryByLabelText(/Show every group/)).toBeNull();
    expect(screen.getByText(/Oversight is off, so you see only the groups you take part in/)).toBeTruthy();
    expect(calls.every((c) => !c.key.includes("oversight=true"))).toBe(true);
  });

  it("explains a refusal when oversight was turned off meanwhile", async () => {
    stubFetch({
      [LIST]: () => Response.json({ data: [GROUP], next_cursor: null }),
      [`${LIST}&oversight=true`]: () => Response.json({ code: "oversight_disabled" }, { status: 403 }),
    });
    renderAs(workspace({ role: "admin", oversight_enabled: true }));
    await screen.findByText("Hunza trip");
    await userEvent.setup().click(screen.getByLabelText(/Show every group/));
    expect(await screen.findByRole("heading", { name: "Oversight is off" })).toBeTruthy();
  });

  it("hides oversight and group creation from a viewer", async () => {
    stubFetch({ [LIST]: () => Response.json({ data: [], next_cursor: null }) });
    renderAs(workspace({ role: "viewer" }));
    await screen.findByText(/No groups yet/);
    expect(screen.queryByLabelText(/Show every group/)).toBeNull();
    expect(screen.queryByRole("button", { name: "New group" })).toBeNull();
  });

  it("creates a group", async () => {
    const calls = stubFetch({
      [LIST]: () => Response.json({ data: [], next_cursor: null }),
      [`POST /api/bff/workspaces/${WORKSPACE_ID}/groups`]: () => Response.json(GROUP, { status: 201 }),
    });
    renderAs(workspace({ role: "member" }));
    await screen.findByText(/No groups yet/);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "New group" }));
    await user.type(screen.getByLabelText("Name"), "Hunza trip");
    await user.click(screen.getByRole("button", { name: "Create group" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("POST"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ name: "Hunza trip", description: null });
    // The dialog closes and the list is read again.
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.filter((c) => c.key === LIST)).toHaveLength(2);
  });

  it("takes the description on one line, as the API refuses line breaks there", async () => {
    stubFetch({ [LIST]: () => Response.json({ data: [], next_cursor: null }) });
    renderAs(workspace({ role: "member" }));
    await screen.findByText(/No groups yet/);
    await userEvent.setup().click(screen.getByRole("button", { name: "New group" }));
    expect(screen.getByLabelText("What it is for (optional)").tagName).toBe("INPUT");
  });
});
