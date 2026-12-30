// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import type { AuditEvent, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import AuditLogPage from "../page";

afterEach(cleanup);

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}`;
const ACTOR = "11111111-2222-4333-8444-555555555555";
const FIRST = `GET ${BASE}/audit-events?limit=50`;
const PEOPLE = {
  [`GET ${BASE}/members?limit=100`]: () =>
    Response.json({
      data: [{ id: ACTOR, display_name: "Ayesha", role: "admin", status: "active", joined_at: "2026-12-01T00:00:00Z" }],
      next_cursor: null,
    }),
  [`GET ${BASE}/groups?limit=100`]: () =>
    Response.json({ data: [{ id: GROUP_ID, name: "Hunza trip", is_manager: true }], next_cursor: null }),
};

function event(overrides: Partial<AuditEvent> = {}): AuditEvent {
  return {
    id: "e1",
    actor: { id: ACTOR, display_name: "Ayesha" },
    action: "member.role_changed",
    entity_type: "membership",
    entity_id: ACTOR,
    summary: "Ayesha made Bilal an Admin",
    created_at: "2026-12-18T10:00:00Z",
    group_id: null,
    actor_type: "user",
    before: { role: "member" },
    after: { role: "admin" },
    ...overrides,
  };
}

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <AuditLogPage />
    </WorkspaceContext.Provider>,
  );
}

describe("audit log page", () => {
  it("is only for Owners and Admins", () => {
    const calls = stubFetch({});
    renderAs(workspace({ role: "member" }));
    expect(screen.getByText(/Only the workspace Owner and Admins/)).toBeTruthy();
    expect(calls).toHaveLength(0);
  });

  it("lists events with who, what, the group and what changed", async () => {
    stubFetch({
      ...PEOPLE,
      [FIRST]: () =>
        Response.json({
          data: [
            event(),
            event({
              id: "e2",
              actor: null,
              action: "expense.created",
              summary: "Dinner was added",
              group_id: GROUP_ID,
              before: null,
              after: null,
            }),
            event({ id: "e3", actor: { id: "x", display_name: null }, summary: "Someone left" }),
          ],
          next_cursor: null,
        }),
    });
    renderAs(workspace({ role: "admin" }));
    expect(await screen.findByText("Ayesha made Bilal an Admin")).toBeTruthy();
    expect(await screen.findByText(/^QRZA in Hunza trip,/)).toBeTruthy();
    expect(screen.getByText(/^A former member,/)).toBeTruthy();
    // In plain words, and only where something changed.
    const changes = screen.getAllByRole("table", { name: "What changed", hidden: true });
    expect(changes).toHaveLength(2);
    expect(within(changes[0]).getByRole("row", { name: "Role member admin", hidden: true })).toBeTruthy();
    expect(screen.getAllByText("Expense created", { selector: "dd" })).toHaveLength(1);
  });

  it("filters by person, action and dates and starts again from the newest", async () => {
    const calls = stubFetch({
      ...PEOPLE,
      [FIRST]: () => Response.json({ data: [event()], next_cursor: "c1" }),
      [`GET ${BASE}/audit-events?limit=50&cursor=c1`]: () => Response.json({ data: [event({ id: "old" })], next_cursor: null }),
    });
    renderAs(workspace({ role: "owner" }));
    await screen.findByText("Ayesha made Bilal an Admin");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Older" }));
    await waitFor(() => expect(calls.some((c) => c.key.endsWith("cursor=c1"))).toBe(true));
    await screen.findByRole("option", { name: "Ayesha" });
    await user.selectOptions(screen.getByLabelText("Who"), ACTOR);
    await user.selectOptions(screen.getByLabelText("What"), "member.role_changed");
    await user.type(screen.getByLabelText("From"), "2026-12-01");
    await user.type(screen.getByLabelText("To"), "2026-12-18");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(calls.some((c) => c.key.includes("actor_id="))).toBe(true));
    const query = new URLSearchParams(calls.find((c) => c.key.includes("actor_id="))!.key.split("?")[1]);
    expect(query.get("actor_id")).toBe(ACTOR);
    expect(query.get("action")).toBe("member.role_changed");
    expect(query.get("from")).toBe(new Date(2026, 11, 1).toISOString());
    expect(query.get("to")).toBe(new Date(2026, 11, 19).toISOString());
    expect(query.get("cursor")).toBeNull();
  });

  it("refuses an end date before the start date without asking the API", async () => {
    const calls = stubFetch({ ...PEOPLE, [FIRST]: () => Response.json({ data: [], next_cursor: null }) });
    renderAs(workspace({ role: "admin" }));
    await screen.findByText("No events match.");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("From"), "2026-12-18");
    await user.type(screen.getByLabelText("To"), "2026-12-01");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByText(/start date must be on or before/)).toBeTruthy();
    expect(calls.filter((c) => c.key.includes("audit-events"))).toHaveLength(1);
  });

  it.each([
    ["security.access_denied", "Security access denied"],
    ["payment_account.revealed", "Payment account revealed"],
  ])("filters by %s", async (action, label) => {
    const filtered = `GET ${BASE}/audit-events?action=${action}&limit=50`;
    const calls = stubFetch({
      ...PEOPLE,
      [FIRST]: () => Response.json({ data: [], next_cursor: null }),
      [filtered]: () => Response.json({ data: [], next_cursor: null }),
    });
    renderAs(workspace({ role: "admin" }));
    await screen.findByText("No events match.");
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("What"), screen.getByRole("option", { name: label, hidden: true }));
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(calls.some((c) => c.key === filtered)).toBe(true));
  });

  it("shows a refused access with its recorded details", async () => {
    stubFetch({
      ...PEOPLE,
      [FIRST]: () =>
        Response.json({
          data: [
            event({
              action: "security.access_denied",
              entity_type: "workspace",
              entity_id: WORKSPACE_ID,
              summary: "Ayesha was refused access with oversight",
              before: null,
              after: { kind: "oversight", method: "GET", route: "/api/v1/workspaces/{workspace_id}", code: "forbidden" },
            }),
          ],
          next_cursor: null,
        }),
    });
    renderAs(workspace({ role: "owner" }));
    expect(await screen.findByText("Ayesha was refused access with oversight")).toBeTruthy();
    const changes = within(screen.getByRole("table", { name: "What changed", hidden: true }));
    for (const row of [
      "Kind None oversight",
      "Method None GET",
      "Route None /api/v1/workspaces/{workspace_id}",
      "Code None forbidden",
    ]) {
      expect(changes.getByRole("row", { name: row, hidden: true })).toBeTruthy();
    }
  });

  it("shows the API's refusal in plain words", async () => {
    stubFetch({ ...PEOPLE, [FIRST]: () => Response.json({ code: "forbidden" }, { status: 403 }) });
    renderAs(workspace({ role: "admin" }));
    expect(await screen.findByText("You don't have permission to do that.")).toBeTruthy();
  });
});
