// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { workspace } from "@/lib/client/__tests__/fixtures";

import { INVITATION_KEY, WorkspaceInvite } from "../workspace-invite";

const PREVIEW = {
  workspace_name: "Flat 4",
  inviter_name: "Bilal",
  role: "member",
  kind: "link",
  expires_at: "2026-12-25T00:00:00Z",
};

const ACCOUNT = {
  id: "u1",
  email: "ayesha@example.pk",
  display_name: "Ayesha",
  email_verified_at: null,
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
const preview = { "/api/public/invitation-preview": () => Response.json(PREVIEW) };

describe("WorkspaceInvite", () => {
  it("previews a shared link without signing in, keeping the token out of every URL", async () => {
    window.history.replaceState(null, "", "/invite#token=tok_1");
    const fetchMock = mockFetch({ ...preview, ...signedOut });
    render(<WorkspaceInvite />);
    expect((await screen.findByText(/Bilal invited you to join/)).textContent).toContain("Member role");
    expect(window.location.hash).toBe("");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBe("tok_1");
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ token: "tok_1" });
    expect(screen.getByText("Sign in or create an account to join.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Sign in" }).getAttribute("href")).toBe("/sign-in?next=%2Finvite");
    expect(screen.getByRole("link", { name: "Create an account" }).getAttribute("href")).toBe(
      "/sign-up?next=%2Finvite",
    );
    for (const url of fetchMock.mock.calls.map((c) => String(c[0]))) expect(url).not.toContain("tok_1");
  });

  it("asks for the invited email address for an email invitation", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    mockFetch({
      "/api/public/invitation-preview": () => Response.json({ ...PREVIEW, kind: "email" }),
      ...signedOut,
    });
    render(<WorkspaceInvite />);
    expect(await screen.findByText(/with the email address the invitation is for/)).toBeTruthy();
  });

  it("joins after signing in, forgets the token and opens the workspace", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    const fetchMock = mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/invitations/accept": () => Response.json(workspace({ role: "member" })),
    });
    render(<WorkspaceInvite />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Join the workspace" }));
    expect((await screen.findByRole("status")).textContent).toBe("You've joined Flat 4.");
    expect(screen.getByRole("link", { name: "Open the workspace" }).getAttribute("href")).toBe(
      `/workspaces/${workspace().id}`,
    );
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBeNull();
    const accept = fetchMock.mock.calls.find((c) => c[0] === "/api/bff/invitations/accept");
    expect(JSON.parse(String((accept![1] as RequestInit).body))).toEqual({ token: "tok_1" });
  });

  it("declines and forgets the token", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    const fetchMock = mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/invitations/reject": () => new Response(null, { status: 204 }),
    });
    render(<WorkspaceInvite />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Decline" }));
    expect((await screen.findByRole("status")).textContent).toBe("You declined the invitation.");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBeNull();
    const reject = fetchMock.mock.calls.find((c) => c[0] === "/api/bff/invitations/reject");
    expect(JSON.parse(String((reject![1] as RequestInit).body))).toEqual({ token: "tok_1" });
  });

  it("forgets an invitation that is no longer valid", async () => {
    window.history.replaceState(null, "", "/invite#token=tok_1");
    mockFetch({
      "/api/public/invitation-preview": () => Response.json({ code: "invitation_invalid" }, { status: 404 }),
    });
    render(<WorkspaceInvite />);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "This invitation is no longer valid. Ask for a new one.",
    );
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBeNull();
  });

  it("forgets the token when joining is refused as no longer valid", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/invitations/accept": () => Response.json({ code: "invitation_invalid" }, { status: 404 }),
    });
    render(<WorkspaceInvite />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Join the workspace" }));
    expect((await screen.findByRole("alert")).textContent).toContain("no longer valid");
    expect(screen.queryByRole("button", { name: "Join the workspace" })).toBeNull();
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBeNull();
  });

  it("keeps an email invitation refused for this account, and lets the user sign out to use another", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    mockFetch({
      "/api/public/invitation-preview": () => Response.json({ ...PREVIEW, kind: "email" }),
      ...signedIn,
      "/api/bff/invitations/accept": () => Response.json({ code: "invitation_invalid" }, { status: 404 }),
      "/api/session/logout": () => new Response(null, { status: 204 }),
    });
    render(<WorkspaceInvite />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Join the workspace" }));
    expect((await screen.findByRole("alert")).textContent).toContain("may be for another email address");
    expect(screen.getByRole("button", { name: "Join the workspace" })).toBeTruthy();
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBe("tok_1");
    await user.click(screen.getByRole("button", { name: "Sign out to use another account" }));
    expect(await screen.findByRole("link", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBe("tok_1");
  });

  it("keeps the token when the preview fails for a passing reason, and tries again when shown again", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    let busy = true;
    mockFetch({
      "/api/public/invitation-preview": () =>
        busy ? Response.json({ code: "rate_limited" }, { status: 429 }) : Response.json(PREVIEW),
      ...signedOut,
    });
    const { rerender } = render(
      <Activity mode="visible">
        <WorkspaceInvite />
      </Activity>,
    );
    expect((await screen.findByRole("alert")).textContent).toBe("Too many attempts. Wait a minute and try again.");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBe("tok_1");
    busy = false;
    rerender(
      <Activity mode="hidden">
        <WorkspaceInvite />
      </Activity>,
    );
    rerender(
      <Activity mode="visible">
        <WorkspaceInvite />
      </Activity>,
    );
    expect(await screen.findByText(/Bilal invited you to join/)).toBeTruthy();
  });

  it("offers a new verification link when the API needs a verified email", async () => {
    window.sessionStorage.setItem(INVITATION_KEY, "tok_1");
    mockFetch({
      ...preview,
      ...signedIn,
      "/api/bff/invitations/accept": () => Response.json({ code: "email_unverified" }, { status: 403 }),
      "/api/session/resend-verification": () => new Response(null, { status: 202 }),
    });
    render(<WorkspaceInvite />);
    const user = userEvent.setup();
    expect(await screen.findByRole("button", { name: "Join the workspace" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Resend verification email" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Join the workspace" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Verify your email address first, then answer the invitation.",
    );
    await user.click(screen.getByRole("button", { name: "Resend verification email" }));
    expect((await screen.findByRole("status")).textContent).toContain("A new verification link is on its way");
    expect(window.sessionStorage.getItem(INVITATION_KEY)).toBe("tok_1");
  });

  it("asks for the link again when there is no token", async () => {
    const fetchMock = mockFetch({});
    render(<WorkspaceInvite />);
    expect((await screen.findByRole("alert")).textContent).toContain("incomplete");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
