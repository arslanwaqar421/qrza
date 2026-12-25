// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { dialogs } from "@/lib/client/dialogs";
import { GroupContext } from "@/lib/client/group";
import type { Group, GroupInvitation, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { GroupInvitations } from "../invitations";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/invitations`;
const LIST = `GET ${BASE}?limit=50`;
const INVITATIONS: GroupInvitation[] = [
  { id: "i1", email: "guide@example.com", status: "pending", expires_at: "2026-12-25T00:00:00Z" },
  { id: "i2", email: "driver@example.com", status: "accepted", expires_at: "2026-12-20T00:00:00Z" },
];

function renderWith(g: Group = group(), ws: Workspace = workspace({ role: "member" }), oversight = false) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider
        value={{ group: g, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}
      >
        <GroupInvitations />
      </GroupContext.Provider>
    </WorkspaceContext.Provider>,
  );
}

describe("group invitations", () => {
  it("invites an email and lists the group's invitations", async () => {
    let items = INVITATIONS;
    const calls = stubFetch({
      [LIST]: () => Response.json({ data: items, next_cursor: null }),
      [`POST ${BASE}`]: () => {
        const created: GroupInvitation = {
          id: "i3",
          email: "cook@example.com",
          status: "pending",
          expires_at: "2026-12-25T00:00:00Z",
        };
        items = [created, ...items];
        return Response.json(created, { status: 201 });
      },
    });
    renderWith();
    expect(await screen.findByText("guide@example.com")).toBeTruthy();
    expect(screen.getByText("Accepted")).toBeTruthy();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Invite by email"), " cook@example.com ");
    await user.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("Invitation sent to cook@example.com.")).toBeTruthy();
    await screen.findByText("cook@example.com");
    expect(calls.find((c) => c.key === `POST ${BASE}`)?.body).toEqual({ email: "cook@example.com" });
    expect((screen.getByLabelText("Invite by email") as HTMLInputElement).value).toBe("");
  });

  it("revokes only a pending invitation, after confirming", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [LIST]: () => Response.json({ data: INVITATIONS, next_cursor: null }),
      [`DELETE ${BASE}/i1`]: () => new Response(null, { status: 204 }),
    });
    renderWith();
    await screen.findByText("guide@example.com");
    const revoke = screen.getAllByRole("button", { name: "Revoke" });
    expect(revoke).toHaveLength(1);
    await userEvent.setup().click(revoke[0]);
    await waitFor(() => expect(calls.some((c) => c.key === `DELETE ${BASE}/i1`)).toBe(true));
    await waitFor(() => expect(calls.filter((c) => c.key === LIST)).toHaveLength(2));
  });

  it("tells the manager when the email is a workspace member's", async () => {
    stubFetch({
      [LIST]: () => Response.json({ data: [], next_cursor: null }),
      [`POST ${BASE}`]: () =>
        Response.json(
          { code: "already_workspace_member", detail: "This person is a member of the workspace." },
          { status: 409 },
        ),
    });
    renderWith();
    expect(await screen.findByText(/No one from outside/)).toBeTruthy();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Invite by email"), "sana@example.com");
    await user.click(screen.getByRole("button", { name: "Send invitation" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Add them as a participant instead");
  });

  it("clears the earlier success when the next invitation is refused", async () => {
    let first = true;
    stubFetch({
      [LIST]: () => Response.json({ data: [], next_cursor: null }),
      [`POST ${BASE}`]: () => {
        if (first) {
          first = false;
          return Response.json(
            { id: "i9", email: "a@example.com", status: "pending", expires_at: "2026-12-25T00:00:00Z" },
            { status: 201 },
          );
        }
        return Response.json({ code: "invitation_already_pending", detail: "Already pending." }, { status: 409 });
      },
    });
    renderWith();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Invite by email"), "a@example.com");
    await user.click(screen.getByRole("button", { name: "Send invitation" }));
    await screen.findByText("Invitation sent to a@example.com.");
    // user-event keeps its own copy of the typed text past form.reset(), so clear it here.
    await user.clear(screen.getByLabelText("Invite by email"));
    await user.type(screen.getByLabelText("Invite by email"), "a@example.com");
    await user.click(screen.getByRole("button", { name: "Send invitation" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Already pending.");
    expect(screen.queryByText(/Invitation sent to/)).toBeNull();
  });

  it("reads the list again after a refused revoke", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let items = INVITATIONS;
    stubFetch({
      [LIST]: () => Response.json({ data: items, next_cursor: null }),
      [`DELETE ${BASE}/i1`]: () => {
        items = [{ ...INVITATIONS[0], status: "accepted" }, INVITATIONS[1]];
        return Response.json({ code: "invitation_not_pending", detail: "Only pending." }, { status: 409 });
      },
    });
    renderWith();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Revoke" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Only pending.");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull());
  });

  it("shows an expiry only where it still matters, and more on request", async () => {
    const calls = stubFetch({
      [LIST]: () => Response.json({ data: INVITATIONS.slice(1), next_cursor: "c1" }),
      [`${LIST}&cursor=c1`]: () => Response.json({ data: INVITATIONS.slice(0, 1), next_cursor: null }),
    });
    renderWith();
    const accepted = (await screen.findByText("driver@example.com")).closest("tr");
    expect(accepted?.textContent).toContain("—");
    await userEvent.setup().click(screen.getByRole("button", { name: "Show more" }));
    await waitFor(() => expect(calls.some((c) => c.key === `${LIST}&cursor=c1`)).toBe(true));
    await screen.findByText("guide@example.com");
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("invites from a personal workspace too", async () => {
    stubFetch({ [LIST]: () => Response.json({ data: [], next_cursor: null }) });
    renderWith(group(), workspace({ type: "personal", role: "owner" }));
    expect(await screen.findByLabelText("Invite by email")).toBeTruthy();
  });

  it("shows an archived group's invitations read-only", async () => {
    stubFetch({ [LIST]: () => Response.json({ data: INVITATIONS, next_cursor: null }) });
    renderWith(group({ status: "archived" }));
    expect(await screen.findByText("guide@example.com")).toBeTruthy();
    expect(screen.queryByLabelText("Invite by email")).toBeNull();
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
  });

  it.each([
    ["a participant who doesn't manage the group", group({ is_manager: false }), workspace({ role: "member" }), false],
    ["oversight", group({ is_manager: false }), workspace({ role: "admin" }), true],
    ["a group creator demoted to Viewer", group(), workspace({ role: "viewer" }), false],
  ])("asks nothing for %s", (_, g, ws, oversight) => {
    const calls = stubFetch({});
    renderWith(g, ws, oversight);
    expect(calls).toHaveLength(0);
    expect(screen.queryByText("People from outside the workspace")).toBeNull();
  });
});
