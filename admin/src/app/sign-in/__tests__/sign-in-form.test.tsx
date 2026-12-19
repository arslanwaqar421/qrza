// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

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
