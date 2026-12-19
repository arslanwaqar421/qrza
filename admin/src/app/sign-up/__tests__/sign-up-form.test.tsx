// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SignUpForm } from "../sign-up-form";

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
  await user.type(screen.getByLabelText("Your name"), "Ayesha");
  await user.type(screen.getByLabelText("Email"), "ayesha@example.pk");
  await user.type(screen.getByLabelText("Password"), "correct horse battery");
  await user.click(screen.getByRole("button", { name: "Create account" }));
}

describe("SignUpForm", () => {
  it("creates the account and goes back to the safe next page", async () => {
    search = "next=%2Fgroup-invite";
    const fetchMock = vi.fn(async () => Response.json({ user: { id: "u1" } }));
    vi.stubGlobal("fetch", fetchMock);
    render(<SignUpForm />);
    await fillAndSubmit();
    expect(replace).toHaveBeenCalledWith("/group-invite");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/session/register");
    expect(JSON.parse(String(init.body))).toEqual({
      email: "ayesha@example.pk",
      password: "correct horse battery",
      display_name: "Ayesha",
    });
  });

  it("ignores an off-site next address and links sign-in with the same next", async () => {
    search = "next=%2F%2Fevil.test";
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ user: {} })));
    render(<SignUpForm />);
    expect(screen.getByRole("link", { name: "Sign in" }).getAttribute("href")).toBe("/sign-in?next=%2F");
    await fillAndSubmit();
    expect(replace).toHaveBeenCalledWith("/");
  });

  it("shows why an email can't be used", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ code: "email_unavailable" }, { status: 409 })));
    render(<SignUpForm />);
    await fillAndSubmit();
    expect((await screen.findByRole("alert")).textContent).toBe("This email cannot be used to create an account.");
    expect(replace).not.toHaveBeenCalled();
  });
});
