// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";
import type { Profile } from "@/lib/client/api";

import AccountPage from "../page";

const setAccount = vi.fn();
vi.mock("@/lib/client/session", () => ({ useSetAccount: () => setAccount }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));

afterEach(() => {
  cleanup();
  setAccount.mockReset();
});

function profile(overrides: Partial<Profile> = {}): Profile {
  return {
    id: "u1",
    email: "ayesha@example.pk",
    email_verified_at: "2026-12-01T00:00:00Z",
    display_name: "Ayesha",
    phone_e164: "+923001234567",
    locale: "en",
    onboarding_completed_at: null,
    last_active_workspace_id: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

describe("account page", () => {
  it("shows the profile with the phone marked as unverified", async () => {
    stubFetch({ "GET /api/bff/me": () => Response.json(profile()) });
    render(<AccountPage />);
    expect(await screen.findByDisplayValue("Ayesha")).toBeTruthy();
    expect(screen.getByText(/ayesha@example.pk \(verified\)/)).toBeTruthy();
    expect(screen.getByText(/Not verified\. It is only shown on your profile/)).toBeTruthy();
  });

  it("sends only what changed and updates the name shown in the app", async () => {
    const calls = stubFetch({
      "GET /api/bff/me": () => Response.json(profile()),
      "PATCH /api/bff/me": () => Response.json(profile({ display_name: "Ayesha K" })),
    });
    render(<AccountPage />);
    const name = await screen.findByLabelText("Display name");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    expect(calls.some((c) => c.key === "PATCH /api/bff/me")).toBe(false);
    await user.clear(name);
    await user.type(name, "Ayesha K");
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(calls.find((c) => c.key === "PATCH /api/bff/me")?.body).toEqual({ display_name: "Ayesha K" });
    expect(setAccount).toHaveBeenCalledWith(expect.objectContaining({ display_name: "Ayesha K" }));
  });

  it("offers no language choice and leaves a stored Urdu locale alone", async () => {
    const calls = stubFetch({
      "GET /api/bff/me": () => Response.json(profile({ locale: "ur" })),
      "PATCH /api/bff/me": () => Response.json(profile({ display_name: "Ayesha K", locale: "ur" })),
    });
    render(<AccountPage />);
    const name = await screen.findByLabelText("Display name");
    expect(screen.queryByLabelText("Language")).toBeNull();
    const user = userEvent.setup();
    await user.type(name, " K");
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(calls.find((c) => c.key === "PATCH /api/bff/me")?.body).toEqual({ display_name: "Ayesha K" });
  });

  it("keeps unsaved notification choices when the profile is saved", async () => {
    const calls = stubFetch({
      "GET /api/bff/me": () => Response.json(profile()),
      "PATCH /api/bff/me": () => Response.json(profile({ display_name: "Ayesha K" })),
      "GET /api/bff/me/notification-preferences": () =>
        Response.json({
          items: [{ category: "comment", mandatory: false, channels: { in_app: true, push: true, email: false } }],
        }),
    });
    render(<AccountPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Comments, email" }));
    await user.type(await screen.findByLabelText("Display name"), " K");
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(calls.filter((c) => c.key === "GET /api/bff/me")).toHaveLength(2));
    expect(screen.getByRole<HTMLInputElement>("checkbox", { name: "Comments, email" }).checked).toBe(true);
  });

  it("clears the phone with null and refuses a number without its country code", async () => {
    const calls = stubFetch({
      "GET /api/bff/me": () => Response.json(profile()),
      "PATCH /api/bff/me": () => Response.json(profile({ phone_e164: null })),
    });
    render(<AccountPage />);
    const phone = await screen.findByLabelText(/Phone/);
    const user = userEvent.setup();
    await user.clear(phone);
    await user.type(phone, "03001234567");
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText(/with its country code/)).toBeTruthy();
    expect(calls.some((c) => c.key === "PATCH /api/bff/me")).toBe(false);
    await user.clear(phone);
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(calls.some((c) => c.key === "PATCH /api/bff/me")).toBe(true));
    expect(calls.find((c) => c.key === "PATCH /api/bff/me")?.body).toEqual({ phone_e164: null });
  });

  it("refuses a display name of only spaces without asking the API", async () => {
    const calls = stubFetch({ "GET /api/bff/me": () => Response.json(profile()) });
    render(<AccountPage />);
    const name = await screen.findByLabelText("Display name");
    const user = userEvent.setup();
    await user.clear(name);
    await user.type(name, "   ");
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Enter a display name.")).toBeTruthy();
    expect(calls.some((c) => c.key === "PATCH /api/bff/me")).toBe(false);
  });

  it("changes the password and says other sign-ins ended", async () => {
    const calls = stubFetch({
      "GET /api/bff/me": () => Response.json(profile()),
      "POST /api/session/password": () => new Response(null, { status: 204 }),
    });
    render(<AccountPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Current password"), "old-password-1");
    await user.type(screen.getByLabelText("New password"), "new-password-12");
    await user.type(screen.getByLabelText("Repeat the new password"), "new-password-12");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText(/signed out everywhere else/)).toBeTruthy();
    expect(calls.find((c) => c.key === "POST /api/session/password")?.body).toEqual({
      current_password: "old-password-1",
      new_password: "new-password-12",
    });
    expect((screen.getByLabelText("Current password") as HTMLInputElement).value).toBe("");
  });

  it("checks the new password before asking the API", async () => {
    const calls = stubFetch({ "GET /api/bff/me": () => Response.json(profile()) });
    render(<AccountPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Current password"), "old-password-1");
    await user.type(screen.getByLabelText("New password"), "new-password-12");
    await user.type(screen.getByLabelText("Repeat the new password"), "new-password-13");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("The new passwords don't match.")).toBeTruthy();
    expect(calls.some((c) => c.key === "POST /api/session/password")).toBe(false);
  });

  it("says when the current password is wrong", async () => {
    stubFetch({
      "GET /api/bff/me": () => Response.json(profile()),
      "POST /api/session/password": () => Response.json({ code: "invalid_current_password" }, { status: 400 }),
    });
    render(<AccountPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Current password"), "wrong-password");
    await user.type(screen.getByLabelText("New password"), "new-password-12");
    await user.type(screen.getByLabelText("Repeat the new password"), "new-password-12");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("The current password is incorrect.")).toBeTruthy();
  });
});
