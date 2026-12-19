// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ForgotPasswordForm } from "../forgot-password-form";

afterEach(cleanup);

async function submit(email: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), email);
  await user.click(screen.getByRole("button", { name: "Send reset link" }));
}

describe("ForgotPasswordForm", () => {
  it("asks for a reset link and gives the same answer for any address", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ForgotPasswordForm />);
    await submit("ayesha@example.pk");
    expect((await screen.findByRole("status")).textContent).toContain("If an account uses that email");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/public/forgot-password");
    expect(JSON.parse(String(init.body))).toEqual({ email: "ayesha@example.pk" });
  });

  it("shows the rate limit", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "rate_limited" }, { status: 429 })));
    render(<ForgotPasswordForm />);
    await submit("ayesha@example.pk");
    expect((await screen.findByRole("alert")).textContent).toBe("Too many attempts. Wait a minute and try again.");
  });
});
