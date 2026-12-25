// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";

import { SignInForm } from "../sign-in-form";

const replace = vi.fn();
let search = "";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(search),
}));

afterEach(() => {
  cleanup();
  replace.mockReset();
  search = "";
});

async function fillAndSubmit() {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), "ayesha@example.pk");
  await user.type(screen.getByLabelText("Password"), "correct horse");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("SignInForm", () => {
  it("signs in and goes to the safe next page", async () => {
    search = "next=%2Fworkspaces";
    const fetchMock = vi.fn(async () => Response.json({ user: { id: "u1", display_name: "Ayesha" } }));
    vi.stubGlobal("fetch", fetchMock);
    render(<SignInForm />);
    await fillAndSubmit();
    expect(replace).toHaveBeenCalledWith("/workspaces");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/session/login");
    expect(JSON.parse(String(init.body))).toEqual({ email: "ayesha@example.pk", password: "correct horse" });
  });

  it("ignores an off-site next address", async () => {
    search = "next=https%3A%2F%2Fevil.test";
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ user: {} })));
    render(<SignInForm />);
    await fillAndSubmit();
    expect(replace).toHaveBeenCalledWith("/");
  });

  it("shows a plain message when the password is wrong", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ code: "invalid_credentials" }, { status: 401 })),
    );
    render(<SignInForm />);
    await fillAndSubmit();
    expect((await screen.findByRole("alert")).textContent).toBe("The email or password is incorrect.");
    expect(replace).not.toHaveBeenCalled();
  });
});

describe("SignInForm links", () => {
  it("links to forgot password and to sign-up with the same next page", () => {
    search = "next=%2Fgroup-invite";
    render(<SignInForm />);
    expect(screen.getByRole("link", { name: "Forgot your password?" }).getAttribute("href")).toBe("/forgot-password");
    expect(screen.getByRole("link", { name: "Create an account" }).getAttribute("href")).toBe(
      "/sign-up?next=%2Fgroup-invite",
    );
  });
});

describe("SignInForm with Google", () => {
  it("offers Google only when it is turned on, as a full page load to the server", () => {
    render(<SignInForm />);
    expect(
      screen.queryByRole("link", { name: "Continue with Google" }),
    ).toBeNull();
    cleanup();
    render(<SignInForm google />);
    expect(
      screen
        .getByRole("link", { name: "Continue with Google" })
        .getAttribute("href"),
    ).toBe("/api/session/google");
    cleanup();
    search = "next=%2Finvite";
    render(<SignInForm google />);
    expect(
      screen
        .getByRole("link", { name: "Continue with Google" })
        .getAttribute("href"),
    ).toBe("/api/session/google?next=%2Finvite");
  });

  it.each([
    [
      "account_exists_link_required",
      "An account with this email already exists. Sign in with your password, then link Google on the Account page.",
    ],
    [
      "email_not_verified",
      "Google hasn't verified this email address, so it can't be used to sign in.",
    ],
    ["oauth_failed", "Signing in with Google didn't work. Try again."],
    ["service_unavailable", "The service is busy. Try again shortly."],
  ])("explains %s", (outcome, message) => {
    search = `google=${outcome}`;
    render(<SignInForm google />);
    expect(screen.getByRole("alert").textContent).toBe(message);
  });

  it("shows nothing for an outcome it does not know, or a cancel", () => {
    search = "google=constructor";
    render(<SignInForm google />);
    expect(screen.queryByRole("alert")).toBeNull();
    cleanup();
    search = "google=cancelled";
    render(<SignInForm google />);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("finishes a Google sign-in with a same-origin POST, then moves on", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    search = "google=signed_in&next=%2Fworkspaces";
    render(<SignInForm google />);
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/workspaces"));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ];
    expect(url).toBe("/api/session/google/finish");
    expect(init.method).toBe("POST");
  });

  it("says so when finishing the Google sign-in fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({ code: "oauth_failed" }, { status: 401 }),
      ),
    );
    search = "google=signed_in";
    render(<SignInForm google />);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Signing in with Google didn't work. Try again.",
    );
    expect(replace).not.toHaveBeenCalled();
  });
});

describe("SignInForm for someone who left", () => {
  const TICKET = "t".repeat(43);
  const LOGIN = "POST /api/session/login";
  const RESTORE = "/api/session/restore";
  const refusals = {
    deactivated: { code: "account_deactivated", reactivation_ticket: TICKET, reactivation_expires_at: "x" },
    deletion_requested: {
      code: "account_deletion_requested",
      cancellation_ticket: TICKET,
      cancellation_expires_at: "x",
      deletion_at: "2027-01-24T10:00:00Z",
    },
  };
  const back = () => Response.json({ user: { id: "u1" } });

  it.each([
    ["deactivated", "Your account is deactivated", "Reactivate my account"],
    ["deletion_requested", "Your account is going to be deleted", "Cancel deletion and sign in"],
  ] as const)("offers to restore an account that is %s and signs in", async (kind, title, button) => {
    search = "next=%2Finvite";
    const calls = stubFetch({
      [LOGIN]: () => Response.json(refusals[kind], { status: 409 }),
      [`POST ${RESTORE}`]: back,
    });
    render(<SignInForm />);
    await fillAndSubmit();
    expect(await screen.findByRole("heading", { name: title })).toBeTruthy();
    if (kind === "deletion_requested") expect(screen.getByText(/deleted on 2027-01-24/)).toBeTruthy();
    await userEvent.setup().click(screen.getByRole("button", { name: button }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/invite"));
    expect(calls.at(-1)).toEqual({ key: `POST ${RESTORE}`, body: { kind, ticket: TICKET } });
    expect(window.location.href).not.toContain(TICKET);
  });

  it("goes back to the form on Not now", async () => {
    const calls = stubFetch({ [LOGIN]: () => Response.json(refusals.deactivated, { status: 409 }) });
    render(<SignInForm />);
    await fillAndSubmit();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Not now" }));
    expect(screen.getByRole("form", { name: "Sign in" })).toBeTruthy();
    expect(calls).toHaveLength(1);
  });

  it("goes back to the form when the offer expired, and stays on it for other errors", async () => {
    let answer = Response.json({ code: "service_unavailable" }, { status: 503 });
    stubFetch({
      [LOGIN]: () => Response.json(refusals.deletion_requested, { status: 409 }),
      [`POST ${RESTORE}`]: () => answer,
    });
    render(<SignInForm />);
    await fillAndSubmit();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Cancel deletion and sign in" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/busy/);
    answer = Response.json({ code: "token_invalid" }, { status: 410 });
    await user.click(screen.getByRole("button", { name: "Cancel deletion and sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe("That took too long. Sign in again.");
    expect(screen.getByRole("form", { name: "Sign in" })).toBeTruthy();
  });

  it("offers it after Google too, without ever seeing the ticket", async () => {
    search = "google=account_closed";
    const calls = stubFetch({
      [`GET ${RESTORE}`]: () => Response.json({ kind: "deletion_requested", deletion_at: "2027-01-24T10:00:00Z" }),
      [`POST ${RESTORE}`]: back,
      [`DELETE ${RESTORE}`]: () => new Response(null, { status: 204 }),
    });
    const first = render(<SignInForm google />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Not now" }));
    await waitFor(() => expect(calls.at(-1)?.key).toBe(`DELETE ${RESTORE}`));
    first.unmount();
    render(<SignInForm google />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Cancel deletion and sign in" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(calls.at(-1)).toEqual({ key: `POST ${RESTORE}`, body: undefined });
  });

  it("asks to sign in again when Google's offer is gone", async () => {
    search = "google=account_closed";
    stubFetch({});
    render(<SignInForm google />);
    expect((await screen.findByRole("alert")).textContent).toBe("That took too long. Sign in again.");
  });

  it.each([
    ["deactivated", /reactivate it/],
    ["deletion", /deleted in 30 days/],
  ])("says what happened after leaving (%s)", (closed, words) => {
    search = `closed=${closed}`;
    render(<SignInForm />);
    expect(screen.getByRole("status").textContent).toMatch(words);
  });
});
