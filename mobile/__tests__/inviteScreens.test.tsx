import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { InvitationPreview } from "../src/api/members";
import type { SessionState } from "../src/auth/session";
import { pendingLinks } from "../src/links/pendingLinks";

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
    signOut: jest.fn(async () => {
      mockSession.set({ status: "signedOut" });
    }),
    // Every list is empty; the workspace home's totals are zero.
    authorized: jest.fn(async (path: string) =>
      path.endsWith("/dashboard")
        ? {
            currency: "PKR",
            outstanding: { owed_to_me: "0.00", i_owe: "0.00", net: "0.00" },
            pending_to_confirm: 0,
            pending_awaiting: 0,
            recent_activity: [],
          }
        : { data: [], next_cursor: null },
    ),
  };
})();
jest.mock("../src/auth/session", () => ({ session: mockSession }));

const mockAccount = { resendVerification: jest.fn(async () => {}) };
jest.mock("../src/api/account", () => mockAccount);

const linkPreview: InvitationPreview = {
  workspace_name: "Flat 4B",
  inviter_name: "Bilal",
  role: "member",
  kind: "link",
  expires_at: "2026-12-25T10:00:00Z",
};

const flat = {
  id: "w1",
  type: "organization",
  name: "Flat 4B",
  description: null,
  base_currency: "PKR",
  settlement_policy: "automatic",
  status: "active",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  role: "member",
  currency_locked: false,
};

const mockMembers = {
  previewInvitation: jest.fn(async (_token: string, _signal?: AbortSignal) => linkPreview),
  acceptInvitation: jest.fn(async (_token: string) => flat),
  rejectInvitation: jest.fn(async (_token: string) => {}),
};
jest.mock("../src/api/members", () => ({
  ...jest.requireActual("../src/api/members"),
  ...mockMembers,
}));

const TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd";
const LINK = `/invite#token=${TOKEN}`;

const user = {
  id: "u1",
  email: "ayesha@example.com",
  display_name: "Ayesha",
  email_verified_at: "2026-12-18T00:00:00Z" as string | null,
  last_active_workspace_id: null,
  onboarding_completed_at: "2026-12-18T00:00:00Z" as string | null | undefined,
};

beforeEach(() => {
  mockSession.set({ status: "signedOut" });
  pendingLinks.clear("invite");
  pendingLinks.takeInviteResume();
});

afterEach(() => {
  jest.restoreAllMocks();
  jest.clearAllMocks();
});

describe("workspace invitation", () => {
  it("shows what the invitation is for without signing in", async () => {
    await renderRouter("src/app", { initialUrl: LINK });
    expect(await screen.findByText("Flat 4B")).toBeTruthy();
    expect(screen.getByText(/Bilal invited you to join/)).toBeTruthy();
    expect(screen.getByText(/as Member\./)).toBeTruthy();
    expect(mockMembers.previewInvitation).toHaveBeenCalledWith(TOKEN, expect.anything());
    expect(screen.queryByRole("button", { name: "Join workspace" })).toBeNull();
    expect(pendingLinks.get("invite")).toBe(TOKEN);
  });

  it("signs in first, then comes back to the invitation", async () => {
    mockSession.signIn.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedIn", user });
    });
    await renderRouter("src/app", { initialUrl: LINK });
    await fireEvent.press(await screen.findByRole("button", { name: "Sign in to answer" }));
    expect(screen).toHavePathname("/sign-in");
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen).toHavePathname("/invite"));
    expect(await screen.findByRole("button", { name: "Join workspace" })).toBeTruthy();
  });

  it("joins, forgets the token and opens the workspace", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: LINK });
    await fireEvent.press(await screen.findByRole("button", { name: "Join workspace" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1"));
    expect(mockMembers.acceptInvitation).toHaveBeenCalledWith(TOKEN);
    expect(pendingLinks.get("invite")).toBeNull();
  });

  it("declines only after confirming", async () => {
    mockSession.set({ status: "signedIn", user });
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    await renderRouter("src/app", { initialUrl: LINK });
    await fireEvent.press(await screen.findByRole("button", { name: "Decline" }));
    expect(mockMembers.rejectInvitation).not.toHaveBeenCalled();
    const buttons = (alert.mock.calls[0]?.[2] ?? []) as AlertButton[];
    await act(async () => {
      buttons.find((button) => button.style === "destructive")?.onPress?.();
    });
    expect(await screen.findByText("Invitation declined")).toBeTruthy();
    expect(mockMembers.rejectInvitation).toHaveBeenCalledWith(TOKEN);
    expect(pendingLinks.get("invite")).toBeNull();
  });

  it("says an invitation is no longer valid and forgets it", async () => {
    mockMembers.previewInvitation.mockRejectedValueOnce(new ApiError(404, "invitation_invalid", "x"));
    await renderRouter("src/app", { initialUrl: LINK });
    expect(await screen.findByText(/no longer valid/)).toBeTruthy();
    expect(pendingLinks.get("invite")).toBeNull();
  });

  it("forgets a shared link refused when joining", async () => {
    mockSession.set({ status: "signedIn", user });
    mockMembers.acceptInvitation.mockRejectedValueOnce(new ApiError(404, "invitation_invalid", "x"));
    await renderRouter("src/app", { initialUrl: LINK });
    await fireEvent.press(await screen.findByRole("button", { name: "Join workspace" }));
    expect(await screen.findByText(/no longer valid/)).toBeTruthy();
    expect(pendingLinks.get("invite")).toBeNull();
  });

  it("keeps an email invitation refused for this account, and signs in with another", async () => {
    mockSession.set({ status: "signedIn", user });
    mockMembers.previewInvitation.mockResolvedValue({ ...linkPreview, kind: "email" });
    mockMembers.acceptInvitation.mockRejectedValueOnce(new ApiError(404, "invitation_invalid", "x"));
    await renderRouter("src/app", { initialUrl: LINK });
    await fireEvent.press(await screen.findByRole("button", { name: "Join workspace" }));
    expect(await screen.findByText(/may be for another email address/)).toBeTruthy();
    expect(pendingLinks.get("invite")).toBe(TOKEN);
    await fireEvent.press(screen.getByRole("button", { name: "Sign in with another account" }));
    expect(mockSession.signOut).toHaveBeenCalled();
    await waitFor(() => expect(screen).toHavePathname("/sign-in"));
    expect(pendingLinks.get("invite")).toBe(TOKEN);
    expect(pendingLinks.takeInviteResume()).toBe("invite");
    mockMembers.previewInvitation.mockResolvedValue(linkPreview);
  });

  it("offers to send a verification email when the API needs one, keeping the token", async () => {
    mockSession.set({ status: "signedIn", user: { ...user, email_verified_at: null } });
    mockMembers.acceptInvitation.mockRejectedValueOnce(new ApiError(403, "email_unverified", "x"));
    await renderRouter("src/app", { initialUrl: LINK });
    expect(await screen.findByRole("button", { name: "Join workspace" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send verification email" })).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Join workspace" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Send verification email" }));
    expect(mockAccount.resendVerification).toHaveBeenCalled();
    expect(pendingLinks.get("invite")).toBe(TOKEN);
  });
});
