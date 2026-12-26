import { router } from "expo-router";
import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError, NetworkError } from "../src/api/errors";
import type { SessionState } from "../src/auth/session";
import { pendingLinks } from "../src/links/pendingLinks";
import { emptyHome } from "./emptyHome";

const mockSession = (() => {
  let state: SessionState = { status: "signedOut" };
  const listeners = new Set<() => void>();
  return {
    getState: () => state,
    onSignOut: () => () => {},
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    set(next: SessionState) {
      state = next;
      listeners.forEach((listener) => listener());
    },
    restore: jest.fn(async () => {}),
    refreshUser: jest.fn(async () => {}),
    signIn: jest.fn(async () => {}),
    register: jest.fn(async () => {}),
    signOut: jest.fn(async () => {}),
    authorized: jest.fn(async () => ({ ...emptyHome, data: [], next_cursor: null })),
  };
})();

jest.mock("../src/auth/session", () => ({ session: mockSession }));

const mockAccount = {
  verifyEmail: jest.fn(async (_token: string) => {}),
  resendVerification: jest.fn(async () => {}),
  forgotPassword: jest.fn(async (_email: string) => {}),
  resetPassword: jest.fn(async (_token: string, _password: string) => {}),
  deactivateAccount: jest.fn(async () => {}),
};
jest.mock("../src/api/account", () => mockAccount);

const mockInvites = {
  previewGroupInvitation: jest.fn(async (_token: string, _signal?: AbortSignal) => preview),
  acceptGroupInvitation: jest.fn(async (_token: string) => ({ workspace_id: "w1", group_id: "g1" })),
  rejectGroupInvitation: jest.fn(async (_token: string) => {}),
};
jest.mock("../src/api/groupInvitations", () => ({
  ...jest.requireActual("../src/api/groupInvitations"),
  ...mockInvites,
}));

const TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd";

/** The link a mail carries; the app's link handling takes the token out of it. */
const link = (kind: string) => `/${kind}#token=${TOKEN}`;

const preview = {
  group_name: "Hunza trip",
  workspace_name: "Friends",
  inviter_name: "Bilal",
  expires_at: "2026-12-25T10:00:00Z",
};

const user = {
  id: "u1",
  email: "ayesha@example.com",
  display_name: "Ayesha",
  email_verified_at: null as string | null,
  last_active_workspace_id: null,
  onboarding_completed_at: "2026-12-18T00:00:00Z" as string | null | undefined,
};

beforeEach(() => {
  mockSession.set({ status: "signedOut" });
  for (const kind of ["verify-email", "reset-password", "group-invite"] as const) {
    pendingLinks.clear(kind);
  }
  pendingLinks.takeInviteResume();
});

afterEach(() => {
  jest.restoreAllMocks();
});

describe("verify email", () => {
  it("verifies once with the token from the link, then forgets it", async () => {
    await renderRouter("src/app", { initialUrl: link("verify-email") });
    expect(await screen.findByText("Your email address is verified.")).toBeTruthy();
    expect(mockAccount.verifyEmail).toHaveBeenCalledTimes(1);
    expect(mockAccount.verifyEmail).toHaveBeenCalledWith(TOKEN);
    expect(pendingLinks.get("verify-email")).toBeNull();
  });

  it("reads the signed-in person's profile again once verified", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: link("verify-email") });
    await screen.findByText("Your email address is verified.");
    expect(mockSession.refreshUser).toHaveBeenCalled();
  });

  it("explains an expired link and offers a new one to an unverified person", async () => {
    mockSession.set({ status: "signedIn", user });
    mockAccount.verifyEmail.mockRejectedValueOnce(new ApiError(410, "token_invalid", "x"));
    await renderRouter("src/app", { initialUrl: link("verify-email") });
    expect(await screen.findByText(/This link is invalid, has expired or was already used/)).toBeTruthy();
    expect(pendingLinks.get("verify-email")).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Send a new link" }));
    expect(mockAccount.resendVerification).toHaveBeenCalled();
    expect(await screen.findByText(/A new verification email is on its way/)).toBeTruthy();
  });

  it("keeps the token after a network failure so the person can retry", async () => {
    mockAccount.verifyEmail.mockRejectedValueOnce(new NetworkError());
    await renderRouter("src/app", { initialUrl: link("verify-email") });
    expect(
      await screen.findByText("Can't reach QRZA. Check your connection and try again."),
    ).toBeTruthy();
    expect(pendingLinks.get("verify-email")).toBe(TOKEN);
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Your email address is verified.")).toBeTruthy();
    expect(mockAccount.verifyEmail).toHaveBeenCalledTimes(2);
  });

  it("says the link is no good when it carried no token", async () => {
    await renderRouter("src/app", { initialUrl: "/verify-email" });
    expect(screen.getByText(/This link is invalid/)).toBeTruthy();
    expect(mockAccount.verifyEmail).not.toHaveBeenCalled();
  });
});

describe("unverified banner", () => {
  it("shows on home with a resend button", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/" });
    expect(await screen.findByText("Verify your email")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Resend verification email" }));
    expect(mockAccount.resendVerification).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/A new link is on its way to ayesha@example.com/)).toBeTruthy();
  });

  it("is not shown once the email is verified", async () => {
    mockSession.set({
      status: "signedIn",
      user: { ...user, email_verified_at: "2026-12-18T00:00:00Z" },
    });
    await renderRouter("src/app", { initialUrl: "/" });
    await screen.findByText("Salaam, Ayesha");
    expect(screen.queryByText("Verify your email")).toBeNull();
    expect(mockSession.refreshUser).not.toHaveBeenCalled();
  });

  it("shows a plain message when resending is rate limited", async () => {
    mockSession.set({ status: "signedIn", user });
    mockAccount.resendVerification.mockRejectedValueOnce(new ApiError(429, "rate_limited", "x"));
    await renderRouter("src/app", { initialUrl: "/" });
    await fireEvent.press(
      await screen.findByRole("button", { name: "Resend verification email" }),
    );
    expect(
      await screen.findByText("Too many attempts. Wait a minute and try again."),
    ).toBeTruthy();
  });
});

describe("forgot password", () => {
  it("is linked from sign-in", async () => {
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.press(screen.getByText("Forgot your password?"));
    expect(screen).toHavePathname("/forgot-password");
  });

  it("checks the email, sends it normalised and never says whether it has an account", async () => {
    await renderRouter("src/app", { initialUrl: "/forgot-password" });
    await fireEvent.press(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText("Enter your email.")).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Email"), " Ayesha@Example.com ");
    await fireEvent.press(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText(/If an account uses that email/)).toBeTruthy();
    expect(mockAccount.forgotPassword).toHaveBeenCalledWith("ayesha@example.com");
  });

  it("keeps a signed-in person out", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/forgot-password" });
    expect(screen).toHavePathname("/");
  });
});

describe("reset password", () => {
  it("sets a new password with the link's token, then forgets the token", async () => {
    await renderRouter("src/app", { initialUrl: link("reset-password") });
    await fireEvent.changeText(screen.getByLabelText("New password"), "a brand new secret");
    await fireEvent.changeText(screen.getByLabelText("Repeat new password"), "a brand new secret");
    await fireEvent.press(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("Password changed")).toBeTruthy();
    expect(mockAccount.resetPassword).toHaveBeenCalledWith(TOKEN, "a brand new secret");
    expect(pendingLinks.get("reset-password")).toBeNull();
  });

  it("checks the password and that both match before sending", async () => {
    await renderRouter("src/app", { initialUrl: link("reset-password") });
    await fireEvent.changeText(screen.getByLabelText("New password"), "short");
    await fireEvent.changeText(screen.getByLabelText("Repeat new password"), "other");
    await fireEvent.press(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("Use at least 10 characters.")).toBeTruthy();
    expect(screen.getByText("The passwords don't match.")).toBeTruthy();
    expect(mockAccount.resetPassword).not.toHaveBeenCalled();
  });

  it("explains an expired link and offers a new one", async () => {
    mockAccount.resetPassword.mockRejectedValueOnce(new ApiError(410, "token_invalid", "x"));
    await renderRouter("src/app", { initialUrl: link("reset-password") });
    await fireEvent.changeText(screen.getByLabelText("New password"), "a brand new secret");
    await fireEvent.changeText(screen.getByLabelText("Repeat new password"), "a brand new secret");
    await fireEvent.press(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText(/This link is invalid, has expired/)).toBeTruthy();
    expect(pendingLinks.get("reset-password")).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Send a new link" }));
    expect(screen).toHavePathname("/forgot-password");
  });

  it("checks the session of a signed-in device once the password changed", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: link("reset-password") });
    await fireEvent.changeText(screen.getByLabelText("New password"), "a brand new secret");
    await fireEvent.changeText(screen.getByLabelText("Repeat new password"), "a brand new secret");
    await fireEvent.press(screen.getByRole("button", { name: "Change password" }));
    await screen.findByText("Password changed");
    expect(mockSession.refreshUser).toHaveBeenCalled();
  });
});

describe("group invitation", () => {
  it("shows what the invitation is for without signing in", async () => {
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    expect(await screen.findByText("Hunza trip")).toBeTruthy();
    expect(screen.getByText(/Bilal invited you to join/)).toBeTruthy();
    expect(mockInvites.previewGroupInvitation).toHaveBeenCalledWith(TOKEN, expect.anything());
    expect(screen.queryByRole("button", { name: "Join group" })).toBeNull();
  });

  it("signs in first, then comes back to the invitation", async () => {
    mockSession.signIn.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: "x" } });
    });
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Sign in to answer" }));
    expect(screen).toHavePathname("/sign-in");
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen).toHavePathname("/group-invite"));
    expect(await screen.findByRole("button", { name: "Join group" })).toBeTruthy();
    expect(pendingLinks.get("group-invite")).toBe(TOKEN);
  });

  it("joins the group and forgets the token", async () => {
    mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: "x" } });
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Join group" }));
    expect(await screen.findByText("You joined Hunza trip")).toBeTruthy();
    expect(mockInvites.acceptGroupInvitation).toHaveBeenCalledWith(TOKEN);
    expect(pendingLinks.get("group-invite")).toBeNull();
  });

  it("offers to send a verification email when the email isn't verified, keeping the token", async () => {
    mockSession.set({ status: "signedIn", user });
    mockInvites.acceptGroupInvitation.mockRejectedValueOnce(
      new ApiError(403, "email_not_verified", "x"),
    );
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Join group" }));
    expect(
      await screen.findByText("Verify your email address first, then answer the invitation."),
    ).toBeTruthy();
    expect(pendingLinks.get("group-invite")).toBe(TOKEN);
    await fireEvent.press(screen.getByRole("button", { name: "Send verification email" }));
    expect(mockAccount.resendVerification).toHaveBeenCalled();
  });

  it("declines only after confirming", async () => {
    mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: "x" } });
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Decline" }));
    expect(mockInvites.rejectGroupInvitation).not.toHaveBeenCalled();
    const buttons = (alert.mock.calls[0]?.[2] ?? []) as AlertButton[];
    await act(async () => {
      buttons.find((button) => button.style === "destructive")?.onPress?.();
    });
    expect(await screen.findByText("Invitation declined")).toBeTruthy();
    expect(mockInvites.rejectGroupInvitation).toHaveBeenCalledWith(TOKEN);
    expect(pendingLinks.get("group-invite")).toBeNull();
  });

  it("says an invitation is no longer valid and forgets it", async () => {
    mockInvites.previewGroupInvitation.mockRejectedValueOnce(
      new ApiError(410, "invitation_invalid", "x"),
    );
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    expect(await screen.findByText(/This invitation is no longer valid/)).toBeTruthy();
    expect(pendingLinks.get("group-invite")).toBeNull();
  });

  it("explains an invitation sent to another address", async () => {
    mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: "x" } });
    mockInvites.acceptGroupInvitation.mockRejectedValueOnce(
      new ApiError(403, "invitation_email_mismatch", "x"),
    );
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Join group" }));
    expect(await screen.findByText(/sent to another email address/)).toBeTruthy();
    expect(screen.getByText("Signed in as ayesha@example.com")).toBeTruthy();
  });

  it("keeps an invitation answered by a workspace member, so it can still be declined", async () => {
    mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: "x" } });
    mockInvites.acceptGroupInvitation.mockRejectedValueOnce(
      new ApiError(409, "already_workspace_member", "x"),
    );
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Join group" }));
    expect(await screen.findByText(/You're already a member of this workspace/)).toBeTruthy();
    expect(pendingLinks.get("group-invite")).toBe(TOKEN);
    expect(screen.getByRole("button", { name: "Decline" })).toBeTruthy();
  });

  it("lets the person switch to the invited account and come back", async () => {
    mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: "x" } });
    mockSession.signOut.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedOut" });
    });
    mockInvites.acceptGroupInvitation.mockRejectedValueOnce(
      new ApiError(403, "invitation_email_mismatch", "x"),
    );
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Join group" }));
    await fireEvent.press(
      await screen.findByRole("button", { name: "Sign in with another account" }),
    );
    expect(mockSession.signOut).toHaveBeenCalled();
    await waitFor(() => expect(screen).toHavePathname("/sign-in"));
    expect(pendingLinks.get("group-invite")).toBe(TOKEN);
    await act(async () => {
      mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: "x" } });
    });
    await waitFor(() => expect(screen).toHavePathname("/group-invite"));
  });

  it("doesn't jump to the invitation on a later sign-in after backing out", async () => {
    await renderRouter("src/app", { initialUrl: link("group-invite") });
    await fireEvent.press(await screen.findByRole("button", { name: "Sign in to answer" }));
    expect(screen).toHavePathname("/sign-in");
    await act(async () => router.back());
    expect(screen).toHavePathname("/group-invite");
    expect(pendingLinks.takeInviteResume()).toBeNull();
  });
});

describe("verify email retries", () => {
  it("sends the token once however fast Try again is pressed", async () => {
    mockAccount.verifyEmail.mockRejectedValueOnce(new NetworkError());
    await renderRouter("src/app", { initialUrl: link("verify-email") });
    const retry = await screen.findByRole("button", { name: "Try again" });
    await act(async () => {
      fireEvent.press(retry);
      fireEvent.press(retry);
    });
    expect(await screen.findByText("Your email address is verified.")).toBeTruthy();
    expect(mockAccount.verifyEmail).toHaveBeenCalledTimes(2);
  });
});

describe("deactivate account", () => {
  /** Press "Deactivate account", check the alert's words, then press its destructive button. */
  async function confirmDeactivate() {
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    await fireEvent.press(screen.getByRole("button", { name: "Deactivate account" }));
    expect(alert.mock.calls[0]?.[1]).toMatch(/signed out everywhere.*signing in/);
    const buttons = (alert.mock.calls[0]?.[2] ?? []) as AlertButton[];
    await act(async () => {
      buttons.find((button) => button.style === "destructive")?.onPress?.();
    });
  }

  it("deactivates after confirming, then lands on sign-in", async () => {
    mockAccount.deactivateAccount.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedOut" });
    });
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    await confirmDeactivate();
    expect(mockAccount.deactivateAccount).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen).toHavePathname("/sign-in"));
  });

  it("does nothing when the dialog is cancelled", async () => {
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    await fireEvent.press(screen.getByRole("button", { name: "Deactivate account" }));
    expect(alert).toHaveBeenCalledTimes(1);
    expect(mockAccount.deactivateAccount).not.toHaveBeenCalled();
  });

  it("says to settle balances first and stays signed in on open_balances", async () => {
    mockAccount.deactivateAccount.mockRejectedValueOnce(new ApiError(409, "open_balances", "x"));
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    await confirmDeactivate();
    expect(await screen.findByText(/Settle them first/)).toBeTruthy();
    expect(screen).toHavePathname("/account");
    expect(screen.getByRole("button", { name: "Deactivate account" })).toBeEnabled();
  });
});
