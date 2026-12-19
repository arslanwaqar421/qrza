// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ResetPasswordForm } from "../reset-password-form";

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

async function fill(password: string, confirm: string) {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("New password"), password);
  await user.type(screen.getByLabelText("Repeat new password"), confirm);
  await user.click(screen.getByRole("button", { name: "Set new password" }));
}

describe("ResetPasswordForm", () => {
  it("sends the fragment's token with the new password and clears the fragment", async () => {
    window.history.replaceState(null, "", "/reset-password#token=tok_abc");
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ResetPasswordForm />);
    expect(window.location.hash).toBe("");
    await fill("a new long password", "a new long password");
    expect((await screen.findByRole("status")).textContent).toContain("Your password is changed");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/public/reset-password");
    expect(JSON.parse(String(init.body))).toEqual({ token: "tok_abc", new_password: "a new long password" });
  });

  it("does not send mismatched passwords", async () => {
    window.history.replaceState(null, "", "/reset-password#token=tok_abc");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<ResetPasswordForm />);
    await fill("a new long password", "another long password");
    expect((await screen.findByRole("alert")).textContent).toBe("The two passwords don't match.");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("offers a new link when the token has expired", async () => {
    window.history.replaceState(null, "", "/reset-password#token=tok_abc");
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "token_invalid" }, { status: 410 })));
    render(<ResetPasswordForm />);
    await fill("a new long password", "a new long password");
    expect((await screen.findByRole("alert")).textContent).toBe("This link is invalid or has expired.");
    expect(screen.getByRole("link", { name: "Ask for a new link" }).getAttribute("href")).toBe("/forgot-password");
  });

  it("shows no form without a token", async () => {
    window.history.replaceState(null, "", "/reset-password");
    render(<ResetPasswordForm />);
    expect((await screen.findByRole("alert")).textContent).toContain("incomplete");
    expect(screen.queryByLabelText("New password")).toBeNull();
  });
});
