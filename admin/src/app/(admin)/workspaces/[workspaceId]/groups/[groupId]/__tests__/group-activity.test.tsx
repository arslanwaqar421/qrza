// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { GroupActivity } from "../group-activity";

afterEach(cleanup);

const URL_BASE = `/api/bff/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/activity`;

function item(id: string, summary: string, actor: { id: string; display_name: string | null } | null = null) {
  return { id, actor, action: "expense.created", entity_type: "expense", entity_id: null, summary, created_at: "2026-12-18T10:00:00Z" };
}

function renderWith(ws: Workspace = workspace({ role: "member" }), oversight = false) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider
        value={{ group: group(), oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}
      >
        <GroupActivity />
      </GroupContext.Provider>
    </WorkspaceContext.Provider>,
  );
}

describe("group activity", () => {
  it("lists the timeline with who did what and pages to older entries", async () => {
    const calls = stubFetch({
      [`GET ${URL_BASE}?limit=50&offset=0`]: () =>
        Response.json({
          items: [item("a", "Dinner was added", { id: "u1", display_name: "Ayesha" }), item("b", "Bilal left", { id: "u2", display_name: null })],
          next_offset: 50,
        }),
      [`GET ${URL_BASE}?limit=50&offset=50`]: () => Response.json({ items: [item("c", "Group created")], next_offset: null }),
    });
    renderWith();
    expect(await screen.findByText("Dinner was added")).toBeTruthy();
    expect(screen.getByText(/Ayesha ·/)).toBeTruthy();
    expect(screen.getByText(/A former member ·/)).toBeTruthy();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Older" }));
    expect(await screen.findByText("Group created")).toBeTruthy();
    expect(screen.getByText(/QRZA ·/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Older" }) as HTMLButtonElement).disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Newer" }));
    await waitFor(() => expect(calls.filter((c) => c.key.endsWith("offset=0"))).toHaveLength(2));
  });

  it("reads through oversight when the group is viewed that way", async () => {
    const calls = stubFetch({
      [`GET ${URL_BASE}?oversight=true&limit=50&offset=0`]: () => Response.json({ items: [], next_offset: null }),
    });
    renderWith(workspace({ role: "admin" }), true);
    expect(await screen.findByText("Nothing has happened in this group yet.")).toBeTruthy();
    expect(calls[0].key).toContain("oversight=true");
  });

  it("explains when oversight has been turned off", async () => {
    stubFetch({
      [`GET ${URL_BASE}?oversight=true&limit=50&offset=0`]: () =>
        Response.json({ code: "oversight_disabled" }, { status: 403 }),
    });
    renderWith(workspace({ role: "admin" }), true);
    expect(await screen.findByRole("heading", { name: "Oversight is off" })).toBeTruthy();
  });
});
