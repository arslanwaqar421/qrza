// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Settlement, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { Settlements } from "../settlements";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}/settlements`;
const LIST = `GET ${API}?group_id=${GROUP_ID}&limit=100`;

function settlement(overrides: Partial<Settlement> = {}): Settlement {
  return {
    id: "s1",
    group_id: GROUP_ID,
    debt_id: "d1",
    expense_id: "e1",
    payer: { id: "u2", display_name: "Sana" },
    recipient: { id: "me", display_name: "Arslan" },
    recorded_by: "u2",
    amount: { amount: "500.00", currency: "PKR" },
    method: "easypaisa",
    note: null,
    status: "pending",
    policy_applied: "recipient_confirmation",
    created_at: "2026-12-18T10:00:00Z",
    completed_at: null,
    responded_at: null,
    response_note: null,
    ...overrides,
  };
}

function wrap(children: ReactNode, ws: Workspace = workspace(), oversight = false) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: group(), oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

const page =
  (data: Settlement[], next_cursor: string | null = null) =>
  () =>
    Response.json({ data, next_cursor });

describe("group payments", () => {
  it("lists payments and lets the recipient confirm one", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let confirmed = false;
    const calls = stubFetch({
      [LIST]: () => page([settlement({ status: confirmed ? "completed" : "pending" })])(),
      [`POST ${API}/s1/confirm`]: () => {
        confirmed = true;
        return Response.json(settlement({ status: "completed" }));
      },
    });
    const onChanged = vi.fn();
    render(wrap(<Settlements onChanged={onChanged} />));
    const row = (await screen.findByText(/Sana paid You by Easypaisa/)).closest("tr")!;
    expect(within(row).getByText("PKR 500.00")).toBeTruthy();
    expect(within(row).getByRole("link", { name: "the expense" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/e1`,
    );
    expect(within(row).queryByRole("button", { name: "Cancel" })).toBeNull();
    await userEvent.setup().click(within(row).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Completed")).toBeTruthy();
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toBeUndefined();
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
  });

  it("rejects with an optional note, and does nothing when the prompt is dismissed", async () => {
    const prompt = vi.spyOn(window, "prompt").mockReturnValueOnce(null).mockReturnValueOnce("  Not received ");
    const calls = stubFetch({
      [LIST]: page([settlement()]),
      [`POST ${API}/s1/reject`]: () => Response.json(settlement({ status: "rejected" })),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("POST"))).toBe(true));
    expect(prompt).toHaveBeenCalledTimes(2);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ note: "Not received" });
  });

  it("shortens a long reject note by characters, never inside an emoji, after saying so", async () => {
    const long = `${"a".repeat(499)}😀tail`;
    vi.spyOn(window, "prompt").mockReturnValue(long);
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const calls = stubFetch({
      [LIST]: page([settlement()]),
      [`POST ${API}/s1/reject`]: () => Response.json(settlement({ status: "rejected" })),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm.mock.calls[0][0]).toMatch(/only the first 500 will be sent/);
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("POST"))).toBe(true));
    const note = (calls.find((c) => c.key.startsWith("POST"))?.body as { note: string }).note;
    expect(note).toBe(`${"a".repeat(499)}😀`);
    expect(Array.from(note)).toHaveLength(500);
  });

  it("lets the person who recorded a pending payment cancel it, and shows an API refusal", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    stubFetch({
      [LIST]: page([settlement({ payer: { id: "me", display_name: "Arslan" }, recipient: { id: "u2", display_name: "Sana" }, recorded_by: "me" })]),
      [`POST ${API}/s1/cancel`]: () => Response.json({ code: "settlement_not_pending" }, { status: 409 }),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("This payment has already been answered or cancelled.")).toBeTruthy();
  });

  it("reloads the list after a refused action, so stale buttons go away", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let lists = 0;
    const onChanged = vi.fn();
    stubFetch({
      [LIST]: () => {
        lists += 1;
        // Meanwhile Sana cancelled it.
        return page([settlement({ status: lists === 1 ? "pending" : "cancelled" })])();
      },
      [`POST ${API}/s1/confirm`]: () => Response.json({ code: "settlement_not_pending" }, { status: 409 }),
    });
    render(wrap(<Settlements onChanged={onChanged} />));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("This payment has already been answered or cancelled.")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull());
    expect(lists).toBe(2);
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("offers no actions to a Viewer, through oversight, or on an answered payment", async () => {
    stubFetch({ [LIST]: page([settlement()]) });
    render(wrap(<Settlements onChanged={vi.fn()} />, workspace({ role: "viewer" })));
    await screen.findByText(/Sana paid You/);
    expect(screen.queryByRole("button")).toBeNull();
    cleanup();

    stubFetch({ [`${LIST}&oversight=true`]: page([settlement()]) });
    render(wrap(<Settlements onChanged={vi.fn()} />, workspace({ role: "admin" }), true));
    const link = await screen.findByRole("link", { name: "the expense" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/e1?view=oversight`);
    expect(screen.queryByRole("button")).toBeNull();
    cleanup();

    stubFetch({ [LIST]: page([settlement({ status: "rejected", response_note: "Wrong amount" })]) });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    expect(await screen.findByText("(Wrong amount)")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });
  it("shows older payments a page at a time", async () => {
    stubFetch({
      [LIST]: page([settlement()], "c1"),
      [`${LIST}&cursor=c1`]: page([settlement({ id: "s2", note: "Older one" })]),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    await screen.findByText(/Sana paid You/);
    await userEvent.setup().click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByText("(Older one)")).toBeTruthy();
    expect(screen.getAllByRole("row")).toHaveLength(3);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });
});
