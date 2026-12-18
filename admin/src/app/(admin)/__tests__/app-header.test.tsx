// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SessionGate } from "@/lib/client/session";

import { AppHeader } from "../app-header";

const router = { replace: vi.fn() };

vi.mock("next/navigation", () => ({ useRouter: () => router }));

const ACCOUNT = {
  id: "u1",
  email: "ayesha@example.pk",
  display_name: "Ayesha",
  email_verified_at: null,
  last_active_workspace_id: null,
};

afterEach(() => {
  cleanup();
  router.replace.mockReset();
  window.history.replaceState(null, "", "/");
});

/** fetch that answers the session read and then the sign-out with `logout`. */
function mockFetch(logout: () => Response) {
  const fetchMock = vi.fn(async (url: string) =>
    url === "/api/session" ? Response.json(ACCOUNT) : logout(),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderShell() {
  return render(
    <SessionGate>
      <AppHeader />
    </SessionGate>,
  );
}

describe("SessionGate", () => {
  it("reads the session once", async () => {
    const fetchMock = mockFetch(() => new Response(null, { status: 204 }));
    renderShell();
    await screen.findByText("Ayesha");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends a signed-out user to sign in, back to the current page", async () => {
    window.history.replaceState(null, "", "/workspaces/w1?tab=members");
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "unauthenticated" }, { status: 401 })));
    renderShell();
    await vi.waitFor(() => expect(router.replace).toHaveBeenCalled());
    expect(router.replace).toHaveBeenCalledWith(
      `/sign-in?next=${encodeURIComponent("/workspaces/w1?tab=members")}`,
    );
  });
});

describe("AppHeader", () => {
  it("goes to sign in after signing out", async () => {
    mockFetch(() => new Response(null, { status: 204 }));
    renderShell();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Sign out" }));
    await vi.waitFor(() => expect(router.replace).toHaveBeenCalledWith("/sign-in"));
  });

  it("stays and shows an error when sign-out fails", async () => {
    mockFetch(() => Response.json({ code: "forbidden" }, { status: 403 }));
    renderShell();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Sign out" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Sign-out failed/);
    expect(router.replace).not.toHaveBeenCalled();
  });
});
