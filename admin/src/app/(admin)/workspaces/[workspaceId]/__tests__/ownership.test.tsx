// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { dialogs } from "@/lib/client/dialogs";
import type { Member, OwnershipTransfer, Workspace } from "@/lib/client/types";
import type { Load } from "@/lib/client/use-load";
import { WorkspaceContext } from "@/lib/client/workspace";

import { OwnershipOffer, OwnershipOfferNotice } from "../ownership";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}/ownership-transfers`;
const PENDING = `GET ${BASE}/pending`;

const MEMBERS: Member[] = [
  { id: "me", display_name: "Arslan", role: "owner", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  { id: "u2", display_name: "Sana", role: "admin", status: "active", joined_at: "2026-12-02T00:00:00Z" },
  { id: "u3", display_name: "Bilal", role: "viewer", status: "active", joined_at: "2026-12-03T00:00:00Z" },
];

function transfer(overrides: Partial<OwnershipTransfer> = {}): OwnershipTransfer {
  return {
    id: "t1",
    workspace_id: WORKSPACE_ID,
    from_user: { id: "me", display_name: "Arslan" },
    to_user: { id: "u2", display_name: "Sana" },
    status: "pending",
    expires_at: "2026-12-25T00:00:00Z",
    created_at: "2026-12-18T00:00:00Z",
    responded_at: null,
    ...overrides,
  };
}

function ready(items: Member[] = MEMBERS): Load<Member[]> {
  return { state: "ready", data: items };
}

function offer(ws: Workspace, members: Load<Member[]>, read: number) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <OwnershipOffer members={members} membersRead={read} />
    </WorkspaceContext.Provider>
  );
}

function renderOffer(ws: Workspace, members: Load<Member[]> = ready()) {
  return render(offer(ws, members, 1));
}

function renderNotice(ws: Workspace, reload = vi.fn()) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload }}>
      <OwnershipOfferNotice />
    </WorkspaceContext.Provider>,
  );
  return reload;
}

describe("ownership offer (Owner)", () => {
  it("offers ownership to another member after confirming", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let pending: OwnershipTransfer | null = null;
    const calls = stubFetch({
      [PENDING]: () => Response.json({ transfer: pending }),
      [`POST ${BASE}`]: () => {
        pending = transfer({ to_user: { id: "u3", display_name: "Bilal" } });
        return Response.json(pending, { status: 201 });
      },
    });
    renderOffer(workspace());
    const select = await screen.findByLabelText("New owner");
    // Never the Owner themselves.
    expect(screen.queryByRole("option", { name: "Arslan" })).toBeNull();
    const user = userEvent.setup();
    await user.selectOptions(select, "u3");
    await user.click(screen.getByRole("button", { name: "Offer ownership" }));
    expect(confirm.mock.calls[0][0].title).toContain("Bilal");
    await screen.findByText(/You offered ownership to Bilal/);
    expect(calls.find((c) => c.key === `POST ${BASE}`)?.body).toEqual({ to_user_id: "u3" });
  });

  it("sends nothing when the Owner does not confirm", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    const calls = stubFetch({ [PENDING]: () => Response.json({ transfer: null }) });
    renderOffer(workspace());
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("New owner"), "u2");
    await user.click(screen.getByRole("button", { name: "Offer ownership" }));
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it("cancels the pending offer and shows the API's refusal", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [PENDING]: () => Response.json({ transfer: transfer() }),
      [`POST ${BASE}/t1/cancel`]: () =>
        Response.json(
          { code: "transfer_not_pending", detail: "This ownership transfer is no longer pending." },
          { status: 409 },
        ),
    });
    renderOffer(workspace());
    expect(await screen.findByText(/You offered ownership to Sana/)).toBeTruthy();
    expect(screen.queryByLabelText("New owner")).toBeNull();
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel offer" }));
    expect((await screen.findByRole("alert")).textContent).toBe("This ownership transfer is no longer pending.");
    expect(calls.some((c) => c.key === `POST ${BASE}/t1/cancel`)).toBe(true);
  });

  it("says when there is no one to hand over to", async () => {
    stubFetch({ [PENDING]: () => Response.json({ transfer: null }) });
    renderOffer(workspace(), ready([MEMBERS[0]]));
    expect(await screen.findByText(/Invite someone first/)).toBeTruthy();
  });

  it("still lets the Owner cancel in an archived workspace, but not offer", async () => {
    stubFetch({ [PENDING]: () => Response.json({ transfer: transfer() }) });
    renderOffer(workspace({ status: "archived" }));
    expect(await screen.findByRole("button", { name: "Cancel offer" })).toBeTruthy();
    cleanup();
    stubFetch({ [PENDING]: () => Response.json({ transfer: null }) });
    renderOffer(workspace({ status: "archived" }));
    await waitFor(() => expect(screen.queryByText("Loading…")).toBeNull());
    expect(screen.queryByRole("region", { name: "Transfer ownership" })).toBeNull();
    expect(screen.queryByText("Loading…")).toBeNull();
  });

  it("reads the offer again when the member list is read again, as removing its target ends it", async () => {
    let pending: OwnershipTransfer | null = transfer();
    const calls = stubFetch({ [PENDING]: () => Response.json({ transfer: pending }) });
    const view = renderOffer(workspace());
    expect(await screen.findByText(/You offered ownership to Sana/)).toBeTruthy();
    pending = null;
    view.rerender(offer(workspace(), ready([MEMBERS[0], MEMBERS[2]]), 2));
    expect(await screen.findByLabelText("New owner")).toBeTruthy();
    expect(calls.filter((c) => c.key === PENDING)).toHaveLength(2);
  });

  it("waits for the member list, and still lets the Owner cancel when it can't be read", async () => {
    const calls = stubFetch({ [PENDING]: () => Response.json({ transfer: null }) });
    const view = render(offer(workspace(), { state: "loading" }, 0));
    expect(calls).toHaveLength(0);
    view.rerender(offer(workspace(), { state: "failed", error: new Error("down") }, 1));
    expect(await screen.findByText(/member list can't be read/)).toBeTruthy();
    expect(calls).toHaveLength(1);
  });

  it("reads the offer again when cancelling finds it already closed", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let pending: OwnershipTransfer | null = transfer();
    stubFetch({
      [PENDING]: () => Response.json({ transfer: pending }),
      [`POST ${BASE}/t1/cancel`]: () => {
        pending = null;
        return Response.json({ code: "transfer_not_pending", detail: "No longer pending." }, { status: 409 });
      },
    });
    renderOffer(workspace());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Cancel offer" }));
    expect(await screen.findByLabelText("New owner")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe("No longer pending.");
  });

  it.each([
    ["an Admin", workspace({ role: "admin" })],
    ["a personal workspace", workspace({ type: "personal" })],
  ])("asks nothing for %s", (_, ws) => {
    const calls = stubFetch({});
    renderOffer(ws);
    expect(calls).toHaveLength(0);
    expect(screen.queryByText("Transfer ownership")).toBeNull();
  });
});

describe("ownership offer notice (target)", () => {
  it("lets the person offered accept, then reloads the workspace", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let pending: OwnershipTransfer | null = transfer({
      from_user: { id: "u1", display_name: "Sana" },
      to_user: { id: "me", display_name: "Arslan" },
    });
    const calls = stubFetch({
      [PENDING]: () => Response.json({ transfer: pending }),
      [`POST ${BASE}/t1/accept`]: () => {
        const done = { ...pending!, status: "accepted" as const };
        pending = null;
        return Response.json(done);
      },
    });
    const reload = renderNotice(workspace({ role: "admin" }));
    expect((await screen.findByText(/Sana offered you ownership of Flat 4/)).textContent).toContain("becomes an Admin");
    await userEvent.setup().click(screen.getByRole("button", { name: "Accept ownership" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText(/offered you ownership/)).toBeNull());
    expect(calls.some((c) => c.key === `POST ${BASE}/t1/accept`)).toBe(true);
  });

  it("declines without reloading the workspace", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [PENDING]: () =>
        Response.json({ transfer: transfer({ from_user: { id: "u1", display_name: null }, to_user: { id: "me", display_name: "Arslan" } }) }),
      [`POST ${BASE}/t1/decline`]: () => Response.json(transfer({ status: "declined" })),
    });
    const reload = renderNotice(workspace({ role: "member" }));
    expect(await screen.findByText(/A former member offered you ownership/)).toBeTruthy();
    await userEvent.setup().click(screen.getByRole("button", { name: "Decline" }));
    await waitFor(() => expect(calls.some((c) => c.key === `POST ${BASE}/t1/decline`)).toBe(true));
    expect(reload).not.toHaveBeenCalled();
  });

  it("removes an offer that closed meanwhile instead of leaving buttons that fail", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let pending: OwnershipTransfer | null = transfer({ to_user: { id: "me", display_name: "Arslan" } });
    stubFetch({
      [PENDING]: () => Response.json({ transfer: pending }),
      [`POST ${BASE}/t1/accept`]: () => {
        pending = null;
        return Response.json({ code: "transfer_not_pending" }, { status: 409 });
      },
    });
    const reload = renderNotice(workspace({ role: "admin" }));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Accept ownership" }));
    await waitFor(() => expect(screen.queryByText(/offered you ownership/)).toBeNull());
    expect(reload).not.toHaveBeenCalled();
  });

  it("offers only Decline in an archived workspace", async () => {
    stubFetch({
      [PENDING]: () => Response.json({ transfer: transfer({ to_user: { id: "me", display_name: "Arslan" } }) }),
    });
    renderNotice(workspace({ role: "viewer", status: "archived" }));
    expect(await screen.findByRole("button", { name: "Decline" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept ownership" })).toBeNull();
  });

  it("shows nothing for an offer to someone else or when none is pending", async () => {
    const calls = stubFetch({ [PENDING]: () => Response.json({ transfer: transfer() }) });
    renderNotice(workspace({ role: "admin" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(screen.queryByText(/offered you ownership/)).toBeNull();
  });

  it.each([
    ["the Owner", workspace({ role: "owner" })],
    ["a personal workspace", workspace({ type: "personal", role: "owner" })],
  ])("asks nothing for %s", (_, ws) => {
    const calls = stubFetch({});
    renderNotice(ws);
    expect(calls).toHaveLength(0);
  });
});
