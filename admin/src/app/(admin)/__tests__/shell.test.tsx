// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { UnreadProvider } from "@/lib/client/notifications";
import { SessionGate } from "@/lib/client/session";

import { SideFoot, SideNav } from "../shell";

// A fresh page load, so nothing of this user stays mounted in the tab.
const leaveTo = vi.hoisted(() => vi.fn());
vi.mock("@/lib/client/leave", () => ({ leaveTo }));
vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

const ACCOUNT = {
  id: "u1",
  email: "ayesha@example.pk",
  display_name: "Ayesha",
  email_verified_at: null,
  last_active_workspace_id: null,
};

afterEach(() => {
  cleanup();
  leaveTo.mockReset();
  window.history.replaceState(null, "", "/");
});

const UNREAD = "/api/bff/me/notifications/unread-count";

/** fetch that answers the session read, the unread count, and then the sign-out with `logout`. */
function mockFetch(logout: () => Response, unread = { count: 0, more: false }) {
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/session") return Response.json(ACCOUNT);
    if (url === UNREAD) return Response.json(unread);
    return logout();
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderShell() {
  return render(
    <SessionGate>
      <UnreadProvider>
        <SideFoot />
      </UnreadProvider>
    </SessionGate>,
  );
}

describe("SessionGate", () => {
  it("reads the session once", async () => {
    const fetchMock = mockFetch(() => new Response(null, { status: 204 }));
    renderShell();
    await screen.findByText("Ayesha");
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/session")).toHaveLength(1);
  });

  it("sends a signed-out user to sign in, back to the current page", async () => {
    window.history.replaceState(null, "", "/workspaces/w1?tab=members");
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "unauthenticated" }, { status: 401 })));
    renderShell();
    await vi.waitFor(() => expect(leaveTo).toHaveBeenCalled());
    expect(leaveTo).toHaveBeenCalledWith(
      `/sign-in?next=${encodeURIComponent("/workspaces/w1?tab=members")}`,
    );
  });
});

describe("SideFoot", () => {
  it("links to the inbox with the unread count", async () => {
    mockFetch(() => new Response(null, { status: 204 }), { count: 3, more: false });
    renderShell();
    const link = await screen.findByRole("link", { name: "Notifications, 3 unread" });
    expect(link.getAttribute("href")).toBe("/notifications");
  });

  it("shows 99+ past 99", async () => {
    mockFetch(() => new Response(null, { status: 204 }), { count: 99, more: true });
    renderShell();
    expect((await screen.findByRole("link", { name: "Notifications, 99+ unread" })).textContent).toContain("99+");
  });

  it("goes to sign in after signing out", async () => {
    mockFetch(() => new Response(null, { status: 204 }));
    renderShell();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Sign out" }));
    await vi.waitFor(() => expect(leaveTo).toHaveBeenCalledWith("/sign-in"));
  });

  it("stays and shows an error when sign-out fails", async () => {
    mockFetch(() => Response.json({ code: "forbidden" }, { status: 403 }));
    renderShell();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Sign out" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Sign-out failed/);
    expect(leaveTo).not.toHaveBeenCalled();
  });
});

describe("SideNav", () => {
  it("marks the open page and says how many things wait", () => {
    render(
      <SideNav
        label="Workspace"
        items={[
          { href: "/w", label: "Home", icon: "home", current: undefined, count: "3", waiting: "3 to confirm" },
          { href: "/w/groups", label: "Groups", icon: "groups", current: "true", gap: true },
        ]}
      />,
    );
    expect(screen.getByRole("link", { name: "Home, 3 to confirm" }).getAttribute("aria-current")).toBeNull();
    expect(screen.getByRole("link", { name: "Groups" }).getAttribute("aria-current")).toBe("true");
    expect(document.querySelector<HTMLElement>(".pill")?.style.getPropertyValue("--at")).toBe("1");
  });
});

describe("colours", () => {
  it("switches between dark and light", async () => {
    mockFetch(() => new Response(null, { status: 204 }));
    renderShell();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Dark mode" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    await user.click(screen.getByRole("button", { name: "Light mode" }));
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });
});
