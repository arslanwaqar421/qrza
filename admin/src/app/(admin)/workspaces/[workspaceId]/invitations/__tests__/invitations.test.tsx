// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { dialogs } from "@/lib/client/dialogs";
import type { Invitation, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import InvitationsPage from "../page";

afterEach(cleanup);

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}/invitations`;
const LINKS = `/api/bff/workspaces/${WORKSPACE_ID}/invitation-links`;
const PENDING: Invitation = {
  id: "i1",
  kind: "email",
  email: "sana@example.pk",
  role: "member",
  max_uses: 1,
  use_count: 0,
  status: "pending",
  expires_at: "2026-12-25T00:00:00Z",
  created_by: "me",
  created_at: "2026-12-18T00:00:00Z",
};

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <InvitationsPage />
    </WorkspaceContext.Provider>,
  );
}

describe("invitations page", () => {
  it("creates a shareable link through invitation-links and shows it once", async () => {
    const calls = stubFetch({
      [`GET ${BASE}`]: () => Response.json({ items: [] }),
      [`POST ${LINKS}`]: () =>
        Response.json({ ...PENDING, id: "i2", kind: "link", email: null, max_uses: 5, token: "tok-123" }, { status: 201 }),
    });
    renderAs(workspace());
    await screen.findByText("No invitations yet.");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Invite someone" }));
    await user.click(screen.getByLabelText("A link anyone can use"));
    await user.type(screen.getByLabelText(/Most people who can join/), "5");
    await user.selectOptions(screen.getByLabelText("Role"), "viewer");
    await user.click(screen.getByRole("button", { name: "Create invitation" }));
    const link = `${window.location.origin}/invite#token=tok-123`;
    expect(await screen.findByText(link)).toBeTruthy();
    expect(calls.find((c) => c.key === `POST ${LINKS}`)?.body).toEqual({
      role: "viewer",
      expires_in_days: 7,
      max_uses: 5,
    });
    expect(calls.some((c) => c.key === `POST ${BASE}`)).toBe(false);
    await user.click(screen.getByRole("button", { name: "Copy link" }));
    expect(await navigator.clipboard.readText()).toBe(link);
    expect(screen.getByRole("button", { name: "Copied" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Copy code" }));
    expect(await navigator.clipboard.readText()).toBe("tok-123");
    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByText(link)).toBeNull();
  });

  it("sends a link with no use limit without max_uses", async () => {
    const calls = stubFetch({
      [`GET ${BASE}`]: () => Response.json({ items: [] }),
      [`POST ${LINKS}`]: () =>
        Response.json({ ...PENDING, id: "i3", kind: "link", email: null, max_uses: null, token: "tok-9" }, { status: 201 }),
    });
    renderAs(workspace());
    await screen.findByText("No invitations yet.");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Invite someone" }));
    await user.click(screen.getByLabelText("A link anyone can use"));
    await user.click(screen.getByRole("button", { name: "Create invitation" }));
    await screen.findByText(`${window.location.origin}/invite#token=tok-9`);
    expect(calls.find((c) => c.key === `POST ${LINKS}`)?.body).toEqual({ role: "member", expires_in_days: 7 });
  });

  it("creates an email invitation through invitations", async () => {
    const calls = stubFetch({
      [`GET ${BASE}`]: () => Response.json({ items: [] }),
      [`POST ${BASE}`]: () => Response.json({ ...PENDING, token: "tok-e" }, { status: 201 }),
    });
    renderAs(workspace());
    await screen.findByText("No invitations yet.");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Invite someone" }));
    await user.type(screen.getByLabelText("Email"), "sana@example.pk");
    await user.click(screen.getByRole("button", { name: "Create invitation" }));
    expect(await screen.findByText(/We've emailed the invitation to sana@example.pk/)).toBeTruthy();
    expect(calls.find((c) => c.key === `POST ${BASE}`)?.body).toEqual({
      kind: "email",
      role: "member",
      expires_in_days: 7,
      email: "sana@example.pk",
    });
  });

  it("offers an Owner Admin only for email invitations, not for links", async () => {
    stubFetch({ [`GET ${BASE}`]: () => Response.json({ items: [] }) });
    renderAs(workspace());
    await screen.findByText("No invitations yet.");
    await userEvent.setup().click(screen.getByRole("button", { name: "Invite someone" }));
    const roleNames = () =>
      Array.from((screen.getByLabelText("Role") as HTMLSelectElement).options).map((o) => o.value);
    expect(roleNames()).toContain("admin");
    await userEvent.setup().click(screen.getByLabelText("A link anyone can use"));
    expect(roleNames()).not.toContain("admin");
    expect((screen.getByLabelText("Role") as HTMLSelectElement).value).toBe("member");
  });

  it("offers an Admin only member and viewer and revokes a pending invitation", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [`GET ${BASE}`]: () => Response.json({ items: [PENDING] }),
      [`POST ${BASE}/i1/revoke`]: () => Response.json({ ...PENDING, status: "revoked" }),
    });
    renderAs(workspace({ role: "admin" }));
    await screen.findByText("sana@example.pk");
    await userEvent.setup().click(screen.getByRole("button", { name: "Invite someone" }));
    const options = Array.from(screen.getByLabelText("Role").querySelectorAll("option")).map((o) => o.value);
    expect(options).toEqual(["member", "viewer"]);
    await userEvent.setup().click(screen.getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(calls.some((c) => c.key === `POST ${BASE}/i1/revoke`)).toBe(true));
  });

  it("does not offer an Admin to revoke an Admin invitation", async () => {
    stubFetch({ [`GET ${BASE}`]: () => Response.json({ items: [{ ...PENDING, role: "admin" }] }) });
    renderAs(workspace({ role: "admin" }));
    await screen.findByText("sana@example.pk");
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
  });

  it("shows nothing to manage to a member and never calls the API", () => {
    const calls = stubFetch({});
    renderAs(workspace({ role: "member" }));
    expect(screen.getByText(/Only Owners and Admins/)).toBeTruthy();
    expect(calls).toHaveLength(0);
  });
});
