import { fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { Profile } from "../src/api/types";
import type { Workspace } from "../src/api/workspaces";
import { emptyHome } from "./emptyHome";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: "2026-12-01T00:00:00Z" as string | null,
    last_active_workspace_id: null as string | null,
    onboarding_completed_at: "2026-12-18T00:00:00Z" as string | null | undefined,
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  updateUser: jest.fn(),
  acceptProfile: jest.fn(),
  expireAccessToken: jest.fn(),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({ session: mockSession }));

const mockAccount = { resendVerification: jest.fn(async () => {}) };
jest.mock("../src/api/account", () => ({
  ...jest.requireActual("../src/api/account"),
  ...mockAccount,
}));

const profile: Profile = {
  id: "u1",
  email: "ayesha@example.com",
  email_verified_at: "2026-12-01T00:00:00Z",
  display_name: "Ayesha",
  phone_e164: "+923001234567",
  locale: "en",
  onboarding_completed_at: "2026-12-18T00:00:00Z",
  last_active_workspace_id: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const flat: Workspace = {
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
  role: "owner",
  currency_locked: false,
};

function myWorkspace(overrides: Record<string, unknown> = {}) {
  return {
    id: "w1",
    type: "organization",
    name: "Flat 4B",
    base_currency: "PKR",
    status: "active",
    role: "owner",
    unread_count: 0,
    unread_more: false,
    last_active: false,
    ...overrides,
  };
}

function calls(method: string, path: string) {
  return mockSession.authorized.mock.calls.filter(
    ([p, o]) => p === path && ((o as RequestOptions | undefined)?.method ?? "GET") === method,
  );
}

afterEach(() => {
  mockSession.authorized.mockClear();
  mockState.user.last_active_workspace_id = null;
  mockState.user.onboarding_completed_at = "2026-12-18T00:00:00Z";
  mockState.user.email_verified_at = "2026-12-01T00:00:00Z";
});

describe("profile", () => {
  it("shows the profile with the phone marked as unverified and saves only what changed", async () => {
    let saved = profile;
    mockApi.handler = (path, options) => {
      if (path === "/me" && !options.method) return profile;
      if (path === "/me" && options.method === "PATCH") {
        saved = { ...saved, ...(options.body as object), updated_at: "2026-12-19T00:00:00Z" };
        return saved;
      }
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/profile" });
    const name = await screen.findByLabelText("Display name");
    expect(screen.getByText(/Not verified\. It's only shown on your profile/)).toBeTruthy();
    expect(screen.getByText("ayesha@example.com (verified)")).toBeTruthy();
    await fireEvent.changeText(name, "  Ayesha K ");
    await fireEvent.press(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(calls("PATCH", "/me")[0][1]).toMatchObject({
      body: { display_name: "Ayesha K" },
    });
    expect(mockSession.acceptProfile).toHaveBeenCalledWith(
      expect.objectContaining({ display_name: "Ayesha K" }),
    );
    // A second change is measured against what the API answered, not the first read.
    await fireEvent.changeText(screen.getByLabelText("Display name"), "Ayesha");
    await fireEvent.press(screen.getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(calls("PATCH", "/me")).toHaveLength(2));
    expect(calls("PATCH", "/me")[1][1]).toMatchObject({ body: { display_name: "Ayesha" } });
  });

  it("offers no language choice and never sends a stored ur locale", async () => {
    const urdu: Profile = { ...profile, locale: "ur" };
    mockApi.handler = (path, options) => {
      if (path === "/me" && !options.method) return urdu;
      if (path === "/me" && options.method === "PATCH") {
        return { ...urdu, ...(options.body as object), updated_at: "2026-12-19T00:00:00Z" };
      }
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/profile" });
    const name = await screen.findByLabelText("Display name");
    expect(screen.queryByText("Language")).toBeNull();
    expect(screen.queryByRole("radio")).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(calls("PATCH", "/me")).toHaveLength(0);
    await fireEvent.changeText(name, "Ayesha K");
    await fireEvent.press(screen.getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(calls("PATCH", "/me")).toHaveLength(1));
    expect((calls("PATCH", "/me")[0][1] as RequestOptions).body).toEqual({
      display_name: "Ayesha K",
    });
  });

  it("refuses a phone number without its country code, and removes an emptied one", async () => {
    mockApi.handler = (path, options) => {
      if (path === "/me" && !options.method) return profile;
      if (path === "/me" && options.method === "PATCH") return { ...profile, phone_e164: null };
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/profile" });
    const phone = await screen.findByLabelText("Phone (optional)");
    await fireEvent.changeText(phone, "0300 1234567");
    await fireEvent.press(screen.getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText(/with its country code/)).toBeTruthy();
    expect(calls("PATCH", "/me")).toHaveLength(0);
    await fireEvent.changeText(phone, "");
    await fireEvent.press(screen.getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(calls("PATCH", "/me")).toHaveLength(1));
    expect(calls("PATCH", "/me")[0][1]).toMatchObject({ body: { phone_e164: null } });
  });
});

describe("change password", () => {
  async function fill(current: string, next: string, again = next) {
    await renderRouter("src/app", { initialUrl: "/change-password" });
    await fireEvent.changeText(await screen.findByLabelText("Current password"), current);
    await fireEvent.changeText(screen.getByLabelText("New password"), next);
    await fireEvent.changeText(screen.getByLabelText("Repeat new password"), again);
    await fireEvent.press(screen.getByRole("button", { name: "Change password" }));
  }

  it("changes it, refreshes the token next time and says other devices were signed out", async () => {
    mockApi.handler = (path, options) => {
      if (path === "/auth/password/change" && options.method === "POST") return undefined;
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await fill("old-password-1", "new-password-12");
    expect(await screen.findByText("Password changed")).toBeTruthy();
    expect(screen.getByText(/You stay\s+signed in here/)).toBeTruthy();
    expect(calls("POST", "/auth/password/change")[0][1]).toMatchObject({
      body: { current_password: "old-password-1", new_password: "new-password-12" },
    });
    expect(mockSession.expireAccessToken).toHaveBeenCalled();
  });

  it("checks the new password before sending anything", async () => {
    mockApi.handler = () => undefined;
    await fill("old-password-1", "short");
    expect(await screen.findByText("Use at least 10 characters.")).toBeTruthy();
    expect(calls("POST", "/auth/password/change")).toHaveLength(0);
  });

  it("says when the current password is wrong", async () => {
    mockApi.handler = (path) => {
      if (path === "/auth/password/change") {
        throw new ApiError(400, "invalid_current_password", null);
      }
      return undefined;
    };
    await fill("wrong-password", "new-password-12");
    expect((await screen.findAllByText("The current password is incorrect.")).length).toBeGreaterThan(0);
    expect(mockSession.expireAccessToken).not.toHaveBeenCalled();
  });
});

describe("workspace switcher", () => {
  it("lists workspaces with the role and unread counts", async () => {
    mockApi.handler = (path, options) => {
      if (path === "/me/workspaces" && !options.method) {
        return {
          data: [
            myWorkspace({ unread_count: 3, last_active: true }),
            myWorkspace({ id: "w2", name: "Family", role: "viewer", unread_more: true }),
          ],
          next_cursor: null,
        };
      }
      if (path === "/me/home") return emptyHome;
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/groups" });
    expect(await screen.findByText("Owner · 3 unread")).toBeTruthy();
    expect(screen.getByText("Viewer · 99+ unread")).toBeTruthy();
  });

  it("remembers a workspace once it opens", async () => {
    mockApi.handler = (path, options) => {
      if (path === "/workspaces/w1" && !options.method) return flat;
      if (path === "/workspaces/w1/groups") return { data: [], next_cursor: null };
      if (path === "/me/active-workspace" && options.method === "PUT") return undefined;
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    await screen.findByText("Flat 4B");
    await waitFor(() => expect(calls("PUT", "/me/active-workspace")).toHaveLength(1));
    expect(calls("PUT", "/me/active-workspace")[0][1]).toMatchObject({ body: { workspace_id: "w1" } });
    expect(mockSession.updateUser).toHaveBeenCalledWith(
      expect.objectContaining({ last_active_workspace_id: "w1" }),
    );
  });

  it("keeps the welcome and says so when recording it fails", async () => {
    mockState.user.onboarding_completed_at = null;
    mockApi.handler = (path, options) => {
      if (path === "/me/home") return emptyHome;
      if (path === "/notifications/unread-count") return { count: 0, more: false };
      if (path === "/me/onboarding/complete") throw new ApiError(503, "service_unavailable", null);
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/" });
    await fireEvent.press(await screen.findByRole("button", { name: "Get started" }));
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByText("Welcome to QRZA")).toBeTruthy();
    expect(mockSession.updateUser).not.toHaveBeenCalled();
  });

  it("doesn't ask again for the workspace already remembered", async () => {
    mockState.user.last_active_workspace_id = "w1";
    mockApi.handler = (path, options) => {
      if (path === "/workspaces/w1" && !options.method) return flat;
      if (path === "/workspaces/w1/groups") return { data: [], next_cursor: null };
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    await screen.findByText("Flat 4B");
    expect(calls("PUT", "/me/active-workspace")).toHaveLength(0);
  });
});

describe("first run", () => {
  function serveHome() {
    mockApi.handler = (path, options) => {
      if (path === "/me/home") return emptyHome;
      if (path === "/notifications/unread-count") return { count: 0, more: false };
      if (path === "/me/onboarding/complete" && options.method === "POST") return undefined;
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
  }

  it("welcomes a new person and records that they've seen it", async () => {
    mockState.user.onboarding_completed_at = null;
    serveHome();
    await renderRouter("src/app", { initialUrl: "/" });
    expect(await screen.findByText("Welcome to QRZA")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Get started" }));
    await waitFor(() => expect(calls("POST", "/me/onboarding/complete")).toHaveLength(1));
    await waitFor(() =>
      expect(mockSession.updateUser).toHaveBeenCalledWith(
        expect.objectContaining({ onboarding_completed_at: expect.any(String) }),
      ),
    );
  });

  it("reads the profile when a sign-in didn't say whether the welcome was seen", async () => {
    mockState.user.onboarding_completed_at = undefined;
    serveHome();
    await renderRouter("src/app", { initialUrl: "/" });
    await screen.findByText(/No groups yet/);
    expect(screen.queryByText("Welcome to QRZA")).toBeNull();
    expect(mockSession.refreshUser).toHaveBeenCalled();
  });
});

describe("new workspace", () => {
  it("asks for a verified email, with a resend, when the API needs one", async () => {
    mockState.user.email_verified_at = null;
    mockApi.handler = (path, options) => {
      if (path === "/workspaces" && options.method === "POST") {
        throw new ApiError(403, "email_not_verified", null);
      }
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/workspaces/new" });
    await fireEvent.changeText(await screen.findByLabelText("Name"), "Office");
    await fireEvent.press(screen.getByRole("button", { name: "Create workspace" }));
    expect(await screen.findByText(/Verify your email to create a workspace/)).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Resend verification email" }));
    await waitFor(() => expect(mockAccount.resendVerification).toHaveBeenCalled());
  });
});

describe("group activity", () => {
  const item = (id: string, summary: string, actor: { id: string; display_name: string | null } | null) => ({
    id,
    actor,
    action: "expense.created",
    entity_type: "expense",
    entity_id: null,
    summary,
    created_at: "2026-12-18T10:00:00Z",
  });

  it("shows who did what, newest first, and pages to older entries", async () => {
    mockApi.handler = (path, options) => {
      if (path === "/workspaces/w1/groups/g1/activity") {
        if (options.query?.cursor === "c1") {
          return { data: [item("c", "Group created", null)], next_cursor: null };
        }
        return {
          data: [
            item("a", "Dinner was added", { id: "u1", display_name: "Ayesha" }),
            item("b", "Bilal left the group", { id: "u2", display_name: null }),
          ],
          next_cursor: "c1",
        };
      }
      throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/activity" });
    expect(await screen.findByText("Dinner was added")).toBeTruthy();
    expect(screen.getByText(/^You · /)).toBeTruthy();
    expect(screen.getByText(/^A former participant · /)).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Show older" }));
    expect(await screen.findByText("Group created")).toBeTruthy();
    expect(screen.getByText(/^QRZA · /)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
  });

  it("explains an empty group", async () => {
    mockApi.handler = (path) => {
      if (path === "/workspaces/w1/groups/g1/activity") return { data: [], next_cursor: null };
      throw new Error(`unexpected ${path}`);
    };
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/activity" });
    expect(await screen.findByText("Nothing has happened in this group yet.")).toBeTruthy();
  });
});
