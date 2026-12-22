// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { type AppNotification, UnreadProvider } from "@/lib/client/notifications";

import NotificationsPage from "../page";

vi.mock("next/navigation", () => ({ usePathname: () => "/notifications" }));

afterEach(cleanup);

const EXPENSE = "9b2f4c1d-3e5a-4b6c-8d7e-0f1a2b3c4d5e";
const FIRST = "GET /api/bff/me/notifications?limit=50&offset=0";
const COUNT = "GET /api/bff/me/notifications/unread-count";

function note(overrides: Partial<AppNotification> = {}): AppNotification {
  return {
    id: "n1",
    workspace_id: WORKSPACE_ID,
    category: "expense_added",
    title: "New expense",
    body: "Ayesha added Dinner",
    entity_type: "expense",
    entity_id: EXPENSE,
    data: { group_id: GROUP_ID, actor_name: "Ayesha" },
    read_at: null,
    created_at: "2026-12-18T10:00:00Z",
    ...overrides,
  };
}

const READ = note({ id: "n2", title: "Password changed", body: "<b>Your password was changed</b>", workspace_id: null, entity_type: null, entity_id: null, data: {}, read_at: "2026-12-18T11:00:00Z" });

function renderPage() {
  render(
    <UnreadProvider>
      <NotificationsPage />
    </UnreadProvider>,
  );
}

describe("notifications inbox", () => {
  it("lists notifications as text, linking those with a target", async () => {
    stubFetch({
      [FIRST]: () => Response.json({ items: [note(), READ], next_offset: null }),
      [COUNT]: () => Response.json({ count: 1, more: false }),
    });
    renderPage();
    const items = within(await screen.findByRole("list", { name: "Notifications" })).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    const link = within(items[0]).getByRole("link", { name: "New expense" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/${EXPENSE}`);
    expect(items[0].textContent).toContain("New");
    // No target, already read: plain text, markup shown as text.
    expect(within(items[1]).queryByRole("link")).toBeNull();
    expect(within(items[1]).getByText("<b>Your password was changed</b>")).toBeTruthy();
    expect(within(items[1]).queryByRole("button")).toBeNull();
  });

  it("marks one read and reads the count again", async () => {
    let count = 1;
    const calls = stubFetch({
      [FIRST]: () => Response.json({ items: [note()], next_offset: null }),
      [COUNT]: () => Response.json({ count, more: false }),
      "POST /api/bff/me/notifications/n1/read": () => {
        count = 0;
        return new Response(null, { status: 204 });
      },
    });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("button", { name: 'Mark "New expense" as read' }));
    await waitFor(() => expect(screen.queryByRole("button", { name: /as read/ })).toBeNull());
    expect(calls.filter((c) => c.key === COUNT)).toHaveLength(2);
  });

  it("marks one read when it is opened", async () => {
    const calls = stubFetch({
      [FIRST]: () => Response.json({ items: [note()], next_offset: null }),
      [COUNT]: () => Response.json({ count: 1, more: false }),
      "POST /api/bff/me/notifications/n1/read": () => new Response(null, { status: 204 }),
    });
    renderPage();
    const link = await screen.findByRole("link", { name: "New expense" });
    link.addEventListener("click", (event) => event.preventDefault());
    await userEvent.setup().click(link);
    await waitFor(() => expect(screen.queryByRole("button", { name: 'Mark "New expense" as read' })).toBeNull());
    expect(calls.map((c) => c.key)).toContain("POST /api/bff/me/notifications/n1/read");
    expect(calls.filter((c) => c.key === COUNT)).toHaveLength(2);
  });

  it("keeps an opened notification unread when marking it fails", async () => {
    const calls = stubFetch({
      [FIRST]: () => Response.json({ items: [note()], next_offset: null }),
      [COUNT]: () => Response.json({ count: 1, more: false }),
      "POST /api/bff/me/notifications/n1/read": () => Response.json({ code: "rate_limited" }, { status: 429 }),
    });
    renderPage();
    const link = await screen.findByRole("link", { name: "New expense" });
    link.addEventListener("click", (event) => event.preventDefault());
    await userEvent.setup().click(link);
    await waitFor(() => expect(calls.map((c) => c.key)).toContain("POST /api/bff/me/notifications/n1/read"));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByRole("button", { name: 'Mark "New expense" as read' })).toBeTruthy();
    expect(calls.filter((c) => c.key === COUNT)).toHaveLength(1);
  });

  it("marks all read, then reads the list and the count again", async () => {
    let unread = true;
    const calls = stubFetch({
      [FIRST]: () =>
        Response.json({ items: [note({ read_at: unread ? null : "2026-12-18T12:00:00Z" })], next_offset: null }),
      [COUNT]: () => Response.json({ count: unread ? 1 : 0, more: false }),
      "POST /api/bff/me/notifications/read-all": () => {
        unread = false;
        return new Response(null, { status: 204 });
      },
    });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Mark all as read" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Mark all as read" })).toBeNull());
    expect(calls.filter((c) => c.key === FIRST)).toHaveLength(2);
    expect(calls.filter((c) => c.key === COUNT)).toHaveLength(2);
  });

  it("shows an error when marking fails", async () => {
    stubFetch({
      [FIRST]: () => Response.json({ items: [note()], next_offset: null }),
      [COUNT]: () => Response.json({ count: 1, more: false }),
      "POST /api/bff/me/notifications/read-all": () => Response.json({ code: "rate_limited" }, { status: 429 }),
    });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Mark all as read" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Too many attempts/);
  });

  it("pages to older notifications", async () => {
    stubFetch({
      [FIRST]: () => Response.json({ items: [note()], next_offset: 50 }),
      "GET /api/bff/me/notifications?limit=50&offset=50": () =>
        Response.json({ items: [note({ id: "n9", title: "Older one", read_at: "2026-12-01T00:00:00Z" })], next_offset: null }),
      [COUNT]: () => Response.json({ count: 1, more: false }),
    });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Older" }));
    expect(await screen.findByRole("link", { name: "Older one" })).toBeTruthy();
  });

  it("says when there are none", async () => {
    stubFetch({
      [FIRST]: () => Response.json({ items: [], next_offset: null }),
      [COUNT]: () => Response.json({ count: 0, more: false }),
    });
    renderPage();
    expect(await screen.findByText("No notifications yet.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Mark all as read" })).toBeNull();
  });
});
