// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { dialogs } from "@/lib/client/dialogs";
import type { Member, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import MembersPage from "../page";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/client/session", () => ({
  useAccount: () => ({ id: "me", display_name: "Arslan" }),
}));

afterEach(() => {
  cleanup();
  replace.mockReset();
});

const MEMBERS: Member[] = [
  { id: "me", display_name: "Arslan", role: "owner", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  { id: "u2", display_name: "Sana", role: "admin", status: "active", joined_at: "2026-12-02T00:00:00Z" },
  { id: "u3", display_name: "Bilal", role: "member", status: "active", joined_at: "2026-12-03T00:00:00Z" },
];
const LIST = `GET /api/bff/workspaces/${WORKSPACE_ID}/members?limit=100`;
const PENDING = `GET /api/bff/workspaces/${WORKSPACE_ID}/ownership-transfers/pending`;
const noOffer = () => Response.json({ transfer: null });

function renderAs(ws: Workspace) {
  return render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <MembersPage />
    </WorkspaceContext.Provider>,
  );
}

describe("members page", () => {
  it("lets the Owner change a role and never edit themselves", async () => {
    const calls = stubFetch({
      [LIST]: () => Response.json({ data: MEMBERS, next_cursor: null }),
      [PENDING]: noOffer,
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}/members/u3`]: () => Response.json({ ...MEMBERS[2], role: "viewer" }),
    });
    renderAs(workspace());
    await screen.findByRole("cell", { name: "Bilal" });
    expect(screen.queryByLabelText("Role of Arslan")).toBeNull();
    await userEvent.setup().selectOptions(screen.getByLabelText("Role of Bilal"), "viewer");
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("PATCH"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("PATCH"))?.body).toEqual({ role: "viewer" });
    expect(screen.queryByRole("button", { name: "Leave workspace" })).toBeNull();
    // The Owner may hand the workspace over to anyone else.
    expect(await screen.findByLabelText("New owner")).toBeTruthy();
  });

  it("shows more members a page at a time", async () => {
    stubFetch({
      [LIST]: () => Response.json({ data: MEMBERS.slice(0, 1), next_cursor: "c1" }),
      [`${LIST}&cursor=c1`]: () => Response.json({ data: MEMBERS.slice(1), next_cursor: null }),
      [PENDING]: noOffer,
    });
    renderAs(workspace());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("cell", { name: MEMBERS[1].display_name })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
    // The ownership offer reads every page, not just those shown.
    expect(screen.getByRole("option", { name: MEMBERS[1].display_name })).toBeTruthy();
  });

  it("shows an Admin only what they may change", async () => {
    stubFetch({ [LIST]: () => Response.json({ data: MEMBERS, next_cursor: null }), [PENDING]: noOffer });
    renderAs(workspace({ role: "admin" }));
    await screen.findByRole("cell", { name: "Bilal" });
    expect(screen.queryByLabelText("Role of Sana")).toBeNull();
    expect(screen.getByLabelText("Role of Bilal")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /^Remove/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Leave workspace" })).toBeTruthy();
  });

  it("removes a member after confirming and shows the API's refusal", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    stubFetch({
      [LIST]: () => Response.json({ data: MEMBERS, next_cursor: null }),
      [PENDING]: noOffer,
      [`DELETE /api/bff/workspaces/${WORKSPACE_ID}/members/u3`]: () =>
        Response.json({ code: "open_balances", detail: "Bilal still owes or is owed money." }, { status: 409 }),
    });
    renderAs(workspace());
    await screen.findByRole("cell", { name: "Bilal" });
    await userEvent.setup().click(screen.getByRole("button", { name: "Remove Bilal" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Bilal still owes or is owed money.");
  });

  it("reads the members again when the user's role changes", async () => {
    const calls = stubFetch({ [LIST]: () => Response.json({ data: MEMBERS, next_cursor: null }), [PENDING]: noOffer });
    const view = renderAs(workspace({ role: "admin" }));
    await screen.findByRole("cell", { name: "Bilal" });
    view.rerender(
      <WorkspaceContext.Provider value={{ workspace: workspace({ role: "owner" }), reload: vi.fn() }}>
        <MembersPage />
      </WorkspaceContext.Provider>,
    );
    // The list again, and every member for the Owner's ownership offer.
    await waitFor(() => expect(calls.filter((c) => c.key === LIST)).toHaveLength(3));
  });
});
