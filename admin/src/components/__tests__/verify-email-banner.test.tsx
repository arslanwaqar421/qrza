// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SessionGate } from "@/lib/client/session";

import { VerifyEmailBanner } from "../verify-email-banner";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));

const ACCOUNT = {
  id: "u1",
  email: "ayesha@example.pk",
  display_name: "Ayesha",
  email_verified_at: null as string | null,
  last_active_workspace_id: null,
};

afterEach(cleanup);

function mockFetch(account: typeof ACCOUNT, resend: () => Response = () => new Response(null, { status: 202 })) {
  const fetchMock = vi.fn(async (url: string) => (url === "/api/session" ? Response.json(account) : resend()));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderBanner() {
  return render(
    <SessionGate>
      <VerifyEmailBanner />
      <p>content</p>
    </SessionGate>,
  );
}

describe("VerifyEmailBanner", () => {
  it("lets an unverified user ask for a new link", async () => {
    const fetchMock = mockFetch(ACCOUNT);
    renderBanner();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Resend verification email" }));
    expect((await screen.findByRole("status")).textContent).toBe("A new link is on its way.");
    const resend = fetchMock.mock.calls.find((c) => c[0] === "/api/session/resend-verification");
    expect((resend as unknown as [string, RequestInit])[1].method).toBe("POST");
  });

  it("shows the rate limit", async () => {
    mockFetch(ACCOUNT, () => Response.json({ code: "rate_limited" }, { status: 429 }));
    renderBanner();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Resend verification email" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Too many attempts. Wait a minute and try again.");
  });

  it("is hidden once the email is verified", async () => {
    mockFetch({ ...ACCOUNT, email_verified_at: "2026-12-01T00:00:00Z" });
    renderBanner();
    await screen.findByText("content");
    expect(screen.queryByRole("button", { name: "Resend verification email" })).toBeNull();
  });
});
