// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { DirectoryEntry, Group, Participant, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { Balances } from "../balances";
import { Participants } from "../participants";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  replace.mockReset();
});

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}`;
const PEOPLE: Participant[] = [
  { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  { user_id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-02T00:00:00Z" },
  { user_id: "u4", display_name: "Old", role: "member", status: "left", joined_at: "2026-12-02T00:00:00Z" },
];
const MEMBERS: DirectoryEntry[] = [
  { id: "me", display_name: "Arslan", role: "owner" },
  { id: "u2", display_name: "Sana", role: "member" },
  { id: "u3", display_name: "Bilal", role: "member" },
];

const PARTICIPANTS = `GET ${BASE}/participants?limit=100`;
const DIRECTORY = `/api/bff/workspaces/${WORKSPACE_ID}/directory`;
const MEMBER_LIST = `GET ${DIRECTORY}?limit=100`;

function wrap(children: ReactNode, g: Group = group(), oversight = false, ws: Workspace = workspace()) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: g, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

describe("participants", () => {
  it("adds a workspace member who isn't in the group yet", async () => {
    const onChanged = vi.fn();
    const calls = stubFetch({
      [PARTICIPANTS]: () => Response.json({ data: PEOPLE, next_cursor: null }),
      [MEMBER_LIST]: () => Response.json({ data: MEMBERS, next_cursor: null }),
      [`POST ${BASE}/participants`]: () => Response.json(PEOPLE[1], { status: 201 }),
    });
    render(wrap(<Participants onChanged={onChanged} />));
    await screen.findByText("Sana");
    expect(screen.queryByText("Old")).toBeNull();
    const form = await screen.findByRole("form", { name: "Add participant" });
    const options = within(form).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["Choose a member", "Bilal"]);
    const user = userEvent.setup();
    await user.selectOptions(within(form).getByRole("combobox"), "u3");
    await user.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(calls.find((c) => c.key === `POST ${BASE}/participants`)?.body).toEqual({ user_id: "u3" });
  });

  it("finds people by asking the directory by name", async () => {
    const calls = stubFetch({
      [PARTICIPANTS]: () => Response.json({ data: PEOPLE, next_cursor: null }),
      [MEMBER_LIST]: () => Response.json({ data: MEMBERS, next_cursor: null }),
      [`GET ${DIRECTORY}?q=zara&limit=100`]: () =>
        Response.json({ data: [{ id: "u9", display_name: "Zara", role: "viewer" }, MEMBERS[1]], next_cursor: null }),
      [`POST ${BASE}/participants`]: () => Response.json(PEOPLE[1], { status: 201 }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />));
    await screen.findByRole("form", { name: "Add participant" });
    const user = userEvent.setup();
    await user.type(screen.getByRole("searchbox", { name: "Find a member" }), "zara");
    await user.click(screen.getByRole("button", { name: "Find" }));
    const form = await screen.findByRole("form", { name: "Add participant" });
    expect(within(form).getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose a member", "Zara"]);
    await user.selectOptions(within(form).getByRole("combobox"), "u9");
    await user.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(calls.find((c) => c.key === `POST ${BASE}/participants`)?.body).toEqual({ user_id: "u9" }));
  });

  it("says when everyone is already in the group", async () => {
    stubFetch({
      [PARTICIPANTS]: () => Response.json({ data: PEOPLE, next_cursor: null }),
      [MEMBER_LIST]: () => Response.json({ data: MEMBERS.slice(0, 2), next_cursor: null }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />));
    expect(await screen.findByText("Everyone in the workspace is already in this group.")).toBeTruthy();
    expect(screen.queryByRole("search")).toBeNull();
  });

  it("offers no changes through oversight", async () => {
    stubFetch({
      [`GET ${BASE}/participants?oversight=true&limit=100`]: () => Response.json({ data: PEOPLE, next_cursor: null }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />, group(), true));
    await screen.findByText("Sana");
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Leave group" })).toBeNull();
  });

  it("leaves the group and goes back to the list, only after the API agrees", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onChanged = vi.fn();
    let refuse = true;
    stubFetch({
      [PARTICIPANTS]: () =>
        Response.json({ data: [{ ...PEOPLE[0], role: "member" }, { ...PEOPLE[1], role: "manager" }], next_cursor: null }),
      [`POST ${BASE}/leave`]: () =>
        refuse ? Response.json({ code: "group_has_debts" }, { status: 409 }) : new Response(null, { status: 204 }),
    });
    render(wrap(<Participants onChanged={onChanged} />, group({ is_manager: false })));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Leave group" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
    refuse = false;
    await user.click(screen.getByRole("button", { name: "Leave group" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith(`/workspaces/${WORKSPACE_ID}/groups`));
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("does not offer the last manager to leave", async () => {
    stubFetch({
      [PARTICIPANTS]: () => Response.json({ data: PEOPLE, next_cursor: null }),
      [MEMBER_LIST]: () => Response.json({ data: MEMBERS, next_cursor: null }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />));
    await screen.findByText("Sana");
    expect(screen.queryByRole("button", { name: "Leave group" })).toBeNull();
  });

  it("does not let a creator who is a workspace Member remove an Owner or Admin", async () => {
    stubFetch({
      [PARTICIPANTS]: () =>
        Response.json({
          data: [
            PEOPLE[0],
            { ...PEOPLE[1], role: "manager" },
            { user_id: "u3", display_name: "Bilal", role: "member", status: "active", joined_at: "2026-12-02T00:00:00Z" },
          ],
          next_cursor: null,
        }),
      [MEMBER_LIST]: () =>
        Response.json({
          data: [{ ...MEMBERS[0], role: "member" }, { ...MEMBERS[1], role: "admin" }, MEMBERS[2]],
          next_cursor: null,
        }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />, group(), false, workspace({ role: "member" })));
    await screen.findByText("Bilal");
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Remove" })).toHaveLength(1));
    const bilal = screen.getByText("Bilal").closest("li");
    expect(bilal && within(bilal).getByRole("button", { name: "Remove" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Leave group" })).toBeTruthy();
  });

  it("shows later participants a page at a time", async () => {
    stubFetch({
      [PARTICIPANTS]: () => Response.json({ data: PEOPLE, next_cursor: "c1" }),
      [`${PARTICIPANTS}&cursor=c1`]: () =>
        Response.json({
          data: [{ user_id: "u3", display_name: "Bilal", role: "member", status: "active", joined_at: "2026-12-02T00:00:00Z" }],
          next_cursor: null,
        }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />, group({ is_manager: false })));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Bilal")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });
});

describe("balances", () => {
  it("says who owes and who is owed, leaving out settled people", async () => {
    stubFetch({
      [`GET ${BASE}/balances`]: () =>
        Response.json({
          currency: "PKR",
          items: [
            { user_id: "me", display_name: "Arslan", net: "1500.00" },
            { user_id: "u2", display_name: "Sana", net: "-1500.00" },
            { user_id: "u3", display_name: "Bilal", net: "0.00" },
          ],
        }),
    });
    render(wrap(<Balances round={0} />));
    expect(await screen.findByText("is owed PKR 1,500.00")).toBeTruthy();
    expect(screen.getByText("owes PKR 1,500.00")).toBeTruthy();
    expect(screen.queryByText("Bilal")).toBeNull();
  });

  it("shows an amount it can't read instead of hiding it", async () => {
    stubFetch({
      [`GET ${BASE}/balances`]: () =>
        Response.json({
          currency: "PKR",
          items: [
            { user_id: "u2", display_name: "Sana", net: "0.00" },
            { user_id: "u3", display_name: "Bilal", net: "1.5e3" },
          ],
        }),
    });
    render(wrap(<Balances round={0} />));
    expect(await screen.findByText("Can't be shown")).toBeTruthy();
    expect(screen.getByText("Bilal")).toBeTruthy();
    expect(screen.queryByText("Everyone is settled up.")).toBeNull();
  });

  it("says when everyone is settled", async () => {
    stubFetch({ [`GET ${BASE}/balances`]: () => Response.json({ currency: "PKR", items: [] }) });
    render(wrap(<Balances round={0} />));
    expect(await screen.findByText("Everyone is settled up.")).toBeTruthy();
  });
});
