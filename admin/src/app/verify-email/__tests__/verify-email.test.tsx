// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { VerifyEmail } from "../verify-email";

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

describe("VerifyEmail", () => {
  it("posts the fragment's token once, clears the fragment and shows success", async () => {
    window.history.replaceState(null, "", "/verify-email#token=tok_123");
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(
      <StrictMode>
        <VerifyEmail />
      </StrictMode>,
    );
    expect((await screen.findByRole("status")).textContent).toBe("Your email address is verified.");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/public/verify-email");
    expect(JSON.parse(String(init.body))).toEqual({ token: "tok_123" });
    expect(window.location.hash).toBe("");
    expect(window.location.pathname).toBe("/verify-email");
  });

  it("explains an expired link", async () => {
    window.history.replaceState(null, "", "/verify-email#token=tok_123");
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "token_invalid" }, { status: 410 })));
    render(<VerifyEmail />);
    expect((await screen.findByRole("alert")).textContent).toBe("This link is invalid or has expired.");
  });

  it("asks for the link again when there is no token, without calling the API", async () => {
    window.history.replaceState(null, "", "/verify-email");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<VerifyEmail />);
    expect((await screen.findByRole("alert")).textContent).toContain("incomplete");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
