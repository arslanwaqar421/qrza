import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton, Share } from "react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { Member } from "../src/api/members";
import type { Role, Workspace } from "../src/api/workspaces";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: null,
    last_active_workspace_id: null,
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({ session: mockSession }));

const mockInvitationLink = jest.fn((_token: string): string | null => null);
jest.mock("../src/links/inviteLink", () => ({
  invitationLink: (token: string) => mockInvitationLink(token),
}));

const CODE = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123-_x";

function workspaceAs(role: Role, extra: Partial<Workspace> = {}): Workspace {
  return {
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
    role,
    currency_locked: false,
    ...extra,
  };
}

const member = (id: string, display_name: string, role: Role): Member => ({
  id,
  display_name,
  role,
  status: "active",
  joined_at: "2026-12-18T00:00:00Z",
});

function serve(workspace: Workspace, members: Member[], extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces/w1" && !options.method) return workspace;
    if (path === "/workspaces" && !options.method) return { items: [workspace], next_offset: null };
    if (path === "/workspaces/w1/members" && !options.method) {
      return { items: members, next_offset: null };
    }
    if (path === "/workspaces/w1/invitations" && !options.method) return { items: [] };
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const people = [
  member("u1", "Ayesha", "owner"),
  member("u2", "Bilal", "admin"),
  member("u3", "Sana", "member"),
];

async function pressDestructive(alert: jest.SpyInstance) {
  const buttons = alert.mock.calls[0][2] as AlertButton[];
  await act(async () => {
    await buttons.find((b) => b.style === "destructive")?.onPress?.();
  });
}

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("members list", () => {
  it("shows members with roles and marks you", async () => {
    serve(workspaceAs("owner"), people);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members" });
    expect(await screen.findByText("Ayesha (you)")).toBeTruthy();
    expect(screen.getByText("Bilal")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Invitations" })).toBeTruthy();
    // The Owner can't leave.
    expect(screen.queryByRole("button", { name: "Leave workspace" })).toBeNull();
  });

  it("lets an Admin open members and viewers but not other Admins", async () => {
    mockState.user.id = "u2";
    try {
      serve(workspaceAs("admin"), [...people, member("u4", "Omar", "admin")]);
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/members" });
      expect(await screen.findByRole("button", { name: /Sana/ })).toBeTruthy();
      expect(screen.queryByRole("button", { name: /Omar/ })).toBeNull();
      expect(screen.queryByRole("button", { name: /Ayesha/ })).toBeNull();
    } finally {
      mockState.user.id = "u1";
    }
  });

  it("lets a member leave after confirming", async () => {
    let left = false;
    serve(workspaceAs("member"), people, (path, options) => {
      if (path === "/workspaces/w1/leave" && options.method === "POST") {
        left = true;
        return null;
      }
      return undefined;
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members" });
    expect(screen.queryByRole("button", { name: "Invitations" })).toBeNull();
    await fireEvent.press(await screen.findByRole("button", { name: "Leave workspace" }));
    await pressDestructive(alert);
    expect(left).toBe(true);
    await waitFor(() => expect(screen).toHavePathname("/"));
  });

  it("does not offer leaving a personal workspace", async () => {
    serve(workspaceAs("member", { type: "personal" }), [member("u1", "Ayesha", "member")]);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members" });
    expect(await screen.findByText("Your personal workspace is just for you.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Leave workspace" })).toBeNull();
  });

  it("explains why leaving was refused", async () => {
    serve(workspaceAs("member"), people, (path, options) => {
      if (options.method === "POST") throw new ApiError(409, "open_balances", "detail");
      return undefined;
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members" });
    await fireEvent.press(await screen.findByRole("button", { name: "Leave workspace" }));
    await pressDestructive(alert);
    expect(
      await screen.findByText("Open balances have to be settled or written off first."),
    ).toBeTruthy();
    expect(screen).toHavePathname("/workspaces/w1/members");
  });
});

describe("one member", () => {
  it("changes a member's role", async () => {
    serve(workspaceAs("owner"), people, (path, options) =>
      options.method === "PATCH" ? people[2] : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members/u3" });
    await fireEvent.press(await screen.findByRole("radio", { name: "Viewer" }));
    await fireEvent.press(screen.getByRole("button", { name: "Save role" }));
    await waitFor(() =>
      expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/members/u3", {
        method: "PATCH",
        body: { role: "viewer" },
      }),
    );
  });

  it("offers Admins only the member and viewer roles", async () => {
    serve(workspaceAs("admin"), people);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members/u3" });
    expect(await screen.findByRole("radio", { name: "Viewer" })).toBeTruthy();
    expect(screen.queryByRole("radio", { name: "Admin" })).toBeNull();
  });

  it("removes a member after confirming", async () => {
    serve(workspaceAs("owner"), people, (path, options) =>
      options.method === "DELETE" ? null : undefined,
    );
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members/u3" });
    await fireEvent.press(await screen.findByRole("button", { name: "Remove from workspace" }));
    await pressDestructive(alert);
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/members/u3", {
      method: "DELETE",
    });
  });

  it("does not offer changes for the Owner", async () => {
    serve(workspaceAs("admin"), people);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/members/u1" });
    expect(await screen.findByText("Ayesha is Owner. You can't change their role.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save role" })).toBeNull();
  });
});

describe("invitations", () => {
  it("creates a code invitation and shows the code once", async () => {
    serve(workspaceAs("owner"), people, (path, options) =>
      path === "/workspaces/w1/invitation-links" && options.method === "POST"
        ? { id: "i1", token: CODE }
        : undefined,
    );
    const share = jest.spyOn(Share, "share").mockResolvedValue({ action: "sharedAction", activityType: undefined });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/invitations/new" });
    await fireEvent.press(await screen.findByRole("radio", { name: "30 days" }));
    await fireEvent.press(screen.getByRole("button", { name: "Create invitation" }));
    expect(await screen.findByText(CODE)).toBeTruthy();
    const post = mockSession.authorized.mock.calls.find(([, o]) => o?.method === "POST");
    // A shared code lets one person in by default.
    expect(post?.[0]).toBe("/workspaces/w1/invitation-links");
    expect(post?.[1]?.body).toEqual({ role: "member", expires_in_days: 30, max_uses: 1 });
    expect(screen.getByLabelText(`Invitation code ${CODE}`)).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Share code" }));
    expect(share.mock.calls[0][0]).toEqual({ message: expect.stringContaining(CODE) });
  });

  it("shares a link to the invitation along with the code when the build has a link host", async () => {
    mockInvitationLink.mockImplementation((token) => `https://app.example.com/invite#token=${token}`);
    serve(workspaceAs("owner"), people, (path, options) =>
      path === "/workspaces/w1/invitation-links" && options.method === "POST"
        ? { id: "i1", token: CODE }
        : undefined,
    );
    const share = jest.spyOn(Share, "share").mockResolvedValue({ action: "sharedAction", activityType: undefined });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/invitations/new" });
    await fireEvent.press(await screen.findByRole("button", { name: "Create invitation" }));
    await fireEvent.press(await screen.findByRole("button", { name: "Share invitation" }));
    const message = (share.mock.calls[0][0] as { message: string }).message;
    expect(message).toContain(`https://app.example.com/invite#token=${CODE}`);
    expect(message).toContain(`enter: ${CODE}`);
    mockInvitationLink.mockReset();
    mockInvitationLink.mockReturnValue(null);
  });

  it("checks the email of an email invitation", async () => {
    serve(workspaceAs("admin"), people, (path, options) =>
      options.method === "POST" ? { id: "i1", token: CODE } : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/invitations/new" });
    await fireEvent.press(await screen.findByRole("radio", { name: "One person by email" }));
    expect(screen.queryByRole("radio", { name: "Admin" })).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Create invitation" }));
    expect(await screen.findByText("Enter their email address.")).toBeTruthy();
    expect(mockSession.authorized).not.toHaveBeenCalledWith(
      "/workspaces/w1/invitations",
      expect.objectContaining({ method: "POST" }),
    );
    await fireEvent.changeText(screen.getByLabelText("Email"), " Sana@Example.com ");
    await fireEvent.press(screen.getByRole("button", { name: "Create invitation" }));
    await waitFor(() => {
      const post = mockSession.authorized.mock.calls.find(([, o]) => o?.method === "POST");
      expect(post?.[1]?.body).toEqual({
        kind: "email",
        email: "sana@example.com",
        role: "member",
        expires_in_days: 7,
      });
    });
  });

  it("offers Admin only for email invitations", async () => {
    serve(workspaceAs("owner"), people, (path, options) =>
      options.method === "POST" ? { id: "i1", token: CODE } : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/invitations/new" });
    expect(await screen.findByRole("radio", { name: "Member" })).toBeTruthy();
    expect(screen.queryByRole("radio", { name: "Admin" })).toBeNull();
    await fireEvent.press(screen.getByRole("radio", { name: "One person by email" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Admin" }));
    // Back to a shared code: Admin goes away and the role falls back to Member.
    await fireEvent.press(screen.getByRole("radio", { name: "Share a code" }));
    expect(screen.queryByRole("radio", { name: "Admin" })).toBeNull();
    await fireEvent.press(screen.getByRole("radio", { name: "No limit" }));
    await fireEvent.press(screen.getByRole("button", { name: "Create invitation" }));
    await waitFor(() => {
      const post = mockSession.authorized.mock.calls.find(([, o]) => o?.method === "POST");
      // No limit sends no max_uses.
      expect(post?.[0]).toBe("/workspaces/w1/invitation-links");
      expect(post?.[1]?.body).toEqual({ role: "member", expires_in_days: 7 });
    });
  });

  it("does not let an Admin revoke an Admin invitation", async () => {
    const invitation = (id: string, role: string) => ({
      id,
      kind: "link",
      email: null,
      role,
      max_uses: 1,
      use_count: 0,
      status: "pending",
      expires_at: "2026-12-25T00:00:00Z",
      created_by: "u1",
      created_at: "2026-12-18T00:00:00Z",
    });
    serve(workspaceAs("admin"), people, (path, options) =>
      path === "/workspaces/w1/invitations" && !options.method
        ? { items: [invitation("i1", "admin"), invitation("i2", "member")] }
        : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/invitations" });
    expect(await screen.findByText(/^Admin · Waiting/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Admin · Waiting/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Member · Waiting/ })).toBeTruthy();
  });

  it("revokes a waiting invitation", async () => {
    const pending = {
      id: "i1",
      kind: "email",
      email: "sana@example.com",
      role: "member",
      max_uses: 1,
      use_count: 0,
      status: "pending",
      expires_at: "2026-12-25T00:00:00Z",
      created_by: "u1",
      created_at: "2026-12-18T00:00:00Z",
    };
    serve(workspaceAs("owner"), people, (path, options) => {
      if (path === "/workspaces/w1/invitations" && !options.method) return { items: [pending] };
      if (path === "/workspaces/w1/invitations/i1/revoke") return { ...pending, status: "revoked" };
      return undefined;
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/invitations" });
    await fireEvent.press(await screen.findByRole("button", { name: /sana@example.com/ }));
    await pressDestructive(alert);
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/invitations/i1/revoke", {
      method: "POST",
    });
  });
});

describe("joining", () => {
  it("joins with a pasted message and opens the workspace", async () => {
    serve(workspaceAs("member"), people, (path) =>
      path === "/invitations/accept" ? workspaceAs("member") : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/join" });
    await fireEvent.changeText(
      screen.getByLabelText("Invitation code"),
      `Join Flat 4B on QRZA. Enter: ${CODE}`,
    );
    await fireEvent.press(screen.getByRole("button", { name: "Join" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1"));
    expect(mockSession.authorized).toHaveBeenCalledWith("/invitations/accept", {
      method: "POST",
      body: { token: CODE },
    });
  });

  it("sends one request when Join is pressed twice", async () => {
    let release: (value: Workspace) => void = () => {};
    const waiting = new Promise<Workspace>((resolve) => {
      release = resolve;
    });
    serve(workspaceAs("member"), people, (path) =>
      path === "/invitations/accept" ? waiting : undefined,
    );
    await renderRouter("src/app", { initialUrl: "/join" });
    await fireEvent.changeText(screen.getByLabelText("Invitation code"), CODE);
    const button = screen.getByRole("button", { name: "Join" });
    await act(async () => {
      void fireEvent.press(button);
      void fireEvent.press(button);
    });
    await act(async () => {
      release(workspaceAs("member"));
    });
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1"));
    const accepts = mockSession.authorized.mock.calls.filter(([p]) => p === "/invitations/accept");
    expect(accepts).toHaveLength(1);
  });

  it("explains an invalid code without sending junk", async () => {
    serve(workspaceAs("member"), people, (path) => {
      if (path === "/invitations/accept") throw new ApiError(404, "invitation_invalid", "x");
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: "/join" });
    await fireEvent.changeText(screen.getByLabelText("Invitation code"), "hello");
    await fireEvent.press(screen.getByRole("button", { name: "Join" }));
    expect(await screen.findByText("Paste the invitation code you were sent.")).toBeTruthy();
    expect(mockSession.authorized).not.toHaveBeenCalledWith("/invitations/accept", expect.anything());
    await fireEvent.changeText(screen.getByLabelText("Invitation code"), CODE);
    await fireEvent.press(screen.getByRole("button", { name: "Join" }));
    expect(
      await screen.findByText("This invitation code isn't valid. Ask for a new one."),
    ).toBeTruthy();
  });
});
