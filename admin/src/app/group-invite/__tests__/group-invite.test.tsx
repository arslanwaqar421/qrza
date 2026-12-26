// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GroupInvite, INVITATION_KEY } from "../group-invite";

const PREVIEW = {
  group_name: "Hunza trip",
  workspace_name: "Friends",
  inviter_name: "Bilal",
  expires_at: "2026-12-25T00:00:00Z",
};

const ACCOUNT = {
  id: "u1",
  email: "ayesha@example.pk",
  display_name: "Ayesha",
  email_verified_at: "2026-12-01T00:00:00Z",
  last_active_workspace_id: null,
};

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
});

type Handler = (url: string, init: RequestInit) => Response;

function mockFetch(routes: Record<string, Handler>) {
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    const handler = routes[url];
    if (!handler) throw new Error(`unexpected ${url}`);
    return handler(url, init);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const signedOut = { "/api/session": () => Response.json({ code: "unauthenticated" }, { status: 401 }) };
const signedIn = { "/api/session": () => Response.json(ACCOUNT) };
const preview = { "/api/public/group-invitation-preview": () => Response.json(PREVIEW) };

describe("GroupInvite", () => {
  it("keeps the token in this tab only, clears the fragment and sends a visitor to sign in without it", async () => {
    window.history.replaceState(null, "", "/group-invite#token=tok_1");
    const fetchMock = mockFetch({ ...preview, ...signedOut });
    render(<GroupInvite />);
    expect(await screen.findByText(/Bilal invited you to join/)).toBeTruthy();
    expect(window.location.hash).toBe("");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBe("tok_1");
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ token: "tok_1" });
    const signIn = screen.getByRole("link", { name: "Sign in" }).getAttribute("href");
    const signUp = screen.getByRole("link", { name: "Create an account" }).getAttribute("href");
    expect(signIn).toBe("/sign-in?next=%2Fgroup-invite");
    expect(signUp).toBe("/sign-up?next=%2Fgroup-invite");
    for (const url of fetchMock.mock.calls.map((c) => String(c[0]))) expect(url).not.toContain("tok_1");
  });

  it("picks the stored token up after signing in, accepts, and forgets it", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    window.history.replaceState(null, "", "/group-invite");
    const fetchMock = mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/group-invitations/accept": () => Response.json({ workspace_id: "w1", group_id: "g1" }),
    });
    render(<GroupInvite />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Join the group" }));
    expect((await screen.findByRole("status")).textContent).toBe("You've joined Hunza trip in Friends.");
    expect(screen.getByRole("link", { name: "Open the group" }).getAttribute("href")).toBe("/workspaces/w1/groups/g1");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBeNull();
    const accept = fetchMock.mock.calls.find((c) => c[0] === "/api/bff/group-invitations/accept");
    expect(JSON.parse(String((accept![1] as RequestInit).body))).toEqual({ token: "tok_1" });
  });

  it("declines and forgets the token", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/group-invitations/reject": () => new Response(null, { status: 204 }),
    });
    render(<GroupInvite />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Decline" }));
    expect((await screen.findByRole("status")).textContent).toBe("You declined the invitation.");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBeNull();
  });

  it("forgets an invitation that is no longer valid", async () => {
    window.history.replaceState(null, "", "/group-invite#token=tok_1");
    mockFetch({
      "/api/public/group-invitation-preview": () => Response.json({ code: "invitation_invalid" }, { status: 410 }),
    });
    render(<GroupInvite />);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "This invitation is no longer valid. Ask for a new one.",
    );
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBeNull();
  });

  it("offers a new verification link when the email is not verified", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/group-invitations/accept": () => Response.json({ code: "email_not_verified" }, { status: 403 }),
      "/api/session/resend-verification": () => new Response(null, { status: 202 }),
    });
    render(<GroupInvite />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Join the group" }));
    await user.click(await screen.findByRole("button", { name: "Resend verification email" }));
    expect((await screen.findByRole("status")).textContent).toContain("A new verification link is on its way");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBe("tok_1");
  });

  it("lets a user signed in with another email sign out", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/group-invitations/accept": () =>
        Response.json({ code: "invitation_email_mismatch" }, { status: 403 }),
      "/api/session/logout": () => new Response(null, { status: 204 }),
    });
    render(<GroupInvite />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Join the group" }));
    await user.click(await screen.findByRole("button", { name: "Sign out to use another account" }));
    expect(await screen.findByRole("link", { name: "Sign in" })).toBeTruthy();
  });

  it("asks for the link again when there is no token", async () => {
    const fetchMock = mockFetch({});
    render(<GroupInvite />);
    expect((await screen.findByRole("alert")).textContent).toContain("incomplete");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("GroupInvite shown again", () => {
  it("reads the session again when the page comes back after signing in", async () => {
    window.history.replaceState(null, "", "/group-invite#token=tok_1");
    let session: () => Response = signedOut["/api/session"];
    mockFetch({ ...preview, "/api/session": () => session() });
    const view = render(
      <Activity mode="visible">
        <GroupInvite />
      </Activity>,
    );
    expect(await screen.findByRole("link", { name: "Sign in" })).toBeTruthy();
    // Next.js hides the page while the visitor signs in, then shows it again.
    await act(async () =>
      view.rerender(
        <Activity mode="hidden">
          <GroupInvite />
        </Activity>,
      ),
    );
    session = signedIn["/api/session"];
    await act(async () =>
      view.rerender(
        <Activity mode="visible">
          <GroupInvite />
        </Activity>,
      ),
    );
    expect(await screen.findByRole("button", { name: "Join the group" })).toBeTruthy();
  });

  it("keeps the answer when shown again after joining", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    const fetchMock = mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/group-invitations/accept": () => Response.json({ workspace_id: "w1", group_id: "g1" }),
    });
    const view = render(
      <Activity mode="visible">
        <GroupInvite />
      </Activity>,
    );
    await userEvent.setup().click(await screen.findByRole("button", { name: "Join the group" }));
    await screen.findByRole("status");
    const calls = fetchMock.mock.calls.length;
    for (const mode of ["hidden", "visible"] as const) {
      await act(async () =>
        view.rerender(
          <Activity mode={mode}>
            <GroupInvite />
          </Activity>,
        ),
      );
    }
    expect(screen.getByRole("status").textContent).toBe("You've joined Hunza trip in Friends.");
    expect(fetchMock.mock.calls.length).toBe(calls);
  });
});
